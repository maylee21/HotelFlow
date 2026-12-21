from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone
from django.db import transaction

from ..models import (
    Room,
    RoomType,
    Booking,
    Rate,
    BookingRateSegment,
    Payment,
    Task
)

from .pricing import expire_rates, calculate_stay
from .billing import simulate_payment, full_refund

ACTIVE_BOOKING_STATUSES = [
    Booking.Status.CONFIRMED,
    Booking.Status.CHECKED_IN
]


def validate_booking_dates(arrival, departure):

    if arrival < timezone.localdate():
        raise ValidationError(
            'Дата заезда не может быть в прошлом.'
        )

    if departure <= arrival:
        raise ValidationError(
            'Дата выезда должна быть позже даты заезда.'
        )


def available_rooms(arrival, departure, exclude_booking_id=None):

    validate_booking_dates(arrival, departure)

    conflicts = Booking.objects.filter(
        status__in=ACTIVE_BOOKING_STATUSES,
        arrival__lt=departure,
        departure__gt=arrival
    )

    if exclude_booking_id is not None:
        conflicts = conflicts.exclude(pk=exclude_booking_id)

    rooms = Room.objects.filter(
        active=True
    ).exclude(
        status=Room.Status.REPAIR
    ).exclude(
        pk__in=conflicts.values('room_id')
    ).select_related('room_type')

    if arrival == timezone.localdate():
        rooms = rooms.filter(status=Room.Status.FREE)

    return rooms


def search_rooms(arrival, departure):

    expire_rates()

    rooms = available_rooms(arrival, departure)

    rates = Rate.objects.filter(
        active=True,
        valid_from__lt=departure,
        valid_to__gt=arrival
    )

    rates_by_category = {}

    for rate in rates:
        rates_by_category.setdefault(
            rate.room_type_id, []
        ).append(rate)

    quotes = {}

    for category_id, category_rates in rates_by_category.items():

        quotes[category_id] = calculate_stay(
            category_rates,
            arrival,
            departure
        )

    results = []

    for room in rooms:

        quote = quotes.get(room.room_type_id)

        if quote is not None:

            results.append({
                'room': room,
                'segments': quote['segments'],
                'nights': quote['nights'],
                'total': quote['total']
            })

    return results

def quote_room(room, arrival, departure, exclude_booking_id=None):

    validate_booking_dates(arrival, departure)

    if not available_rooms(
        arrival,
        departure,
        exclude_booking_id=exclude_booking_id
    ).filter(pk=room.pk).exists():

        raise ValidationError(
            'Номер недоступен на выбранные даты.'
        )

    rates = Rate.objects.filter(
        room_type_id=room.room_type_id,
        active=True,
        valid_from__lt=departure,
        valid_to__gt=arrival
    )

    quote = calculate_stay(
        rates, arrival, departure
    )

    if quote is None:
        raise ValidationError(
            'Отсутствует тариф на часть периода проживания.'
        )

    return quote

def quote_snapshot(quote):

    return {
        'total': str(quote['total']),
        'cancel_hours': quote['cancel_hours'],
        'segments': [
            {
                'rate_id': segment['rate'].pk,
                'start_date': segment['start_date'].isoformat(),
                'end_date': segment['end_date'].isoformat(),
                'night_price': str(segment['night_price'])
            }
            for segment in quote['segments']
        ]
    }

def save_rate_segments(booking, quote):

    BookingRateSegment.objects.bulk_create([
        BookingRateSegment(
            booking=booking,
            rate=segment['rate'],
            start_date=segment['start_date'],
            end_date=segment['end_date'],
            night_price=segment['night_price'],
            free_cancel_hours=segment['rate'].free_cancel_hours
        )
        for segment in quote['segments']
    ])

@transaction.atomic
def create_direct_booking(
    guest,
    room_id,
    arrival,
    departure,
    expected_quote,
    idempotency_key
):

    room = Room.objects.select_for_update().get(pk=room_id)

    existing_payment = Payment.objects.filter(
        idempotency_key=idempotency_key
    ).select_related('booking').first()

    if existing_payment:

        if existing_payment.booking.guest_id != guest.pk:
            raise ValidationError(
                'Некорректный идентификатор платежа.'
            )

        return existing_payment.booking

    RoomType.objects.select_for_update().get(
        pk=room.room_type_id
    )

    quote = quote_room(room, arrival, departure)

    if quote_snapshot(quote) != expected_quote:
        raise ValidationError(
            'Стоимость или условия тарифа изменились. '
            'Выполните поиск повторно.'
        )

    booking = Booking.objects.create(
        guest=guest,
        room=room,
        rate=quote['segments'][0]['rate'],
        arrival=arrival,
        departure=departure,
        total_amount=quote['total'],
        cancel_hours=quote['cancel_hours'],
        status=Booking.Status.CONFIRMED,
        source=Booking.Source.DIRECT
    )

    save_rate_segments(booking, quote)

    simulate_payment(booking, idempotency_key)

    return booking

def scheduled_checkin(arrival):

    return timezone.make_aware(
        datetime.combine(
            arrival,
            time(14, 0)
        )
    )

def service_deadline(booking):

    minimum_deadline = timezone.now() + timedelta(hours=2)

    if booking.status == Booking.Status.CHECKED_IN:
        return minimum_deadline

    return max(
        scheduled_checkin(booking.arrival),
        minimum_deadline
    )

def cancellation_deadline(booking):

    return scheduled_checkin(
        booking.arrival
    ) - timedelta(
        hours=booking.cancel_hours
    )

def can_cancel_booking(booking):

    return (
        booking.status == Booking.Status.CONFIRMED
        and timezone.now() <= cancellation_deadline(booking)
    )

@transaction.atomic
def cancel_booking(booking_id, actor):

    initial_booking = Booking.objects.get(pk=booking_id)

    room = Room.objects.select_for_update().get(
        pk=initial_booking.room_id
    )

    booking = Booking.objects.select_for_update().get(
        pk=booking_id
    )

    if booking.room_id != room.pk:
        raise ValidationError(
            'Бронирование было изменено. Повторите попытку.'
        )

    if booking.guest.user_id != actor.pk:
        raise ValidationError(
            'Вы не можете отменить чужое бронирование.'
        )

    if not can_cancel_booking(booking):
        raise ValidationError(
            'Отмена бронирования недоступна.'
        )

    full_refund(booking)

    booking.tasks.filter(
        service__isnull=False,
        status__in=[
            Task.Status.CREATED,
            Task.Status.IN_PROGRESS
        ]
    ).update(
        status=Task.Status.CANCELLED
    )

    booking.status = Booking.Status.CANCELLED

    booking.save(update_fields=['status'])

    return booking

def booking_snapshot(booking):

    return {
        'room_id': booking.room_id,
        'arrival': booking.arrival.isoformat(),
        'departure': booking.departure.isoformat(),
        'total': str(booking.total_amount),
        'cancel_hours': booking.cancel_hours,
        'status': booking.status,
        'segment_ids': list(
            booking.rate_segments.order_by('pk').values_list(
                'pk', flat=True
            )
        )
    }

@transaction.atomic
def change_booking_dates(
    booking_id,
    actor,
    arrival,
    departure,
    expected_booking,
    expected_quote,
    idempotency_key
):

    initial_booking = Booking.objects.get(pk=booking_id)

    room = Room.objects.select_for_update().get(
        pk=initial_booking.room_id
    )

    booking = Booking.objects.select_for_update().get(
        pk=booking_id
    )

    if booking.room_id != room.pk:
        raise ValidationError(
            'Бронирование было изменено. Повторите попытку.'
        )

    if booking.guest.user_id != actor.pk:
        raise ValidationError(
            'Вы не можете изменять чужое бронирование.'
        )

    if not can_cancel_booking(booking):
        raise ValidationError(
            'Изменение бронирования недоступно.'
        )

    if booking_snapshot(booking) != expected_booking:
        raise ValidationError(
            'Бронирование изменилось. Повторите расчёт.'
        )

    if (
        booking.arrival == arrival
        and booking.departure == departure
    ):
        raise ValidationError(
            'Выбранные даты совпадают с текущими.'
        )

    RoomType.objects.select_for_update().get(
        pk=room.room_type_id
    )

    quote = quote_room(
        room,
        arrival,
        departure,
        exclude_booking_id=booking.pk
    )

    if quote_snapshot(quote) != expected_quote:
        raise ValidationError(
            'Стоимость проживания изменилась. Повторите расчёт.'
        )

    old_total = booking.total_amount
    new_total = quote['total']

    booking.arrival = arrival
    booking.departure = departure
    booking.total_amount = new_total
    booking.rate = quote['segments'][0]['rate']
    booking.cancel_hours = quote['cancel_hours']

    booking.save(update_fields=[
        'arrival',
        'departure',
        'total_amount',
        'rate',
        'cancel_hours'
    ])

    booking.rate_segments.all().delete()

    save_rate_segments(booking, quote)

    booking.tasks.filter(
        service__isnull=False,
        status__in=[
            Task.Status.CREATED,
            Task.Status.IN_PROGRESS
        ]
    ).update(
        due_at=service_deadline(booking)
    )

    if old_total != new_total:

        full_refund(booking)

        simulate_payment(
            booking,
            idempotency_key
        )

    return booking