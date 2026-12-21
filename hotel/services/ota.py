from django.core.exceptions import ValidationError
from django.db import transaction

from ..models import (
    User,
    Guest,
    Room,
    RoomType,
    Booking,
    Task
)

from .reservations import (
    quote_room,
    save_rate_segments
)


def can_cancel_ota(booking):

    return (
        booking.source == Booking.Source.OTA
        and booking.status == Booking.Status.CONFIRMED
    )

@transaction.atomic
def create_ota_booking(
    actor,
    room_id,
    arrival,
    departure,
    external_ref,
    full_name,
    email,
    phone
):

    if actor.role != User.Role.ADMIN:

        raise ValidationError(
            'Создание OTA-бронирований доступно только администратору.'
        )

    external_ref = external_ref.strip()

    if not external_ref:

        raise ValidationError(
            'Укажите внешний идентификатор бронирования.'
        )

    room = Room.objects.select_for_update().get(
        pk=room_id
    )

    RoomType.objects.select_for_update().get(
        pk=room.room_type_id
    )

    if Booking.objects.filter(
        source=Booking.Source.OTA,
        external_ref=external_ref
    ).exists():

        raise ValidationError(
            'Бронирование с таким внешним идентификатором уже существует.'
        )

    quote = quote_room(
        room,
        arrival,
        departure
    )

    guest = Guest.objects.create(
        user=None,
        full_name=full_name,
        email=email,
        phone=phone
    )

    booking = Booking.objects.create(
        guest=guest,
        room=room,
        rate=quote['segments'][0]['rate'],
        arrival=arrival,
        departure=departure,
        status=Booking.Status.CONFIRMED,
        source=Booking.Source.OTA,
        external_ref=external_ref,
        total_amount=quote['total'],
        cancel_hours=quote['cancel_hours']
    )

    save_rate_segments(
        booking,
        quote
    )

    return booking

@transaction.atomic
def cancel_ota_booking(booking_id, actor):

    if actor.role != User.Role.ADMIN:

        raise ValidationError(
            'Отмена OTA-бронирований доступна только администратору.'
        )

    initial_booking = Booking.objects.get(
        pk=booking_id
    )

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

    if not can_cancel_ota(booking):

        raise ValidationError(
            'Отмена этого OTA-бронирования недоступна.'
        )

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

    booking.save(
        update_fields=['status']
    )

    return booking