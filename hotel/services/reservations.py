from django.core.exceptions import ValidationError
from django.utils import timezone
from django.db import transaction

from ..models import (
    Room,
    RoomType,
    Booking,
    Rate,
    BookingRateSegment,
    Payment
)

from .pricing import expire_rates, calculate_stay
from .billing import simulate_payment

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

def quote_room(room, arrival, departure):

    validate_booking_dates(arrival, departure)

    if not available_rooms(
        arrival, departure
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