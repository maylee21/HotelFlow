from django.core.exceptions import ValidationError
from django.utils import timezone

from ..models import Room, Booking, Rate
from .pricing import expire_rates, calculate_stay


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