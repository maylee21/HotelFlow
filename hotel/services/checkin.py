from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import User, Booking, Guest, Room, Task

from .inventory import record_room_status
from .precheckin import save_guest_document
from .encryption import decrypt_document


def can_checkin(booking):

    today = timezone.localdate()

    return (
        booking.status == Booking.Status.CONFIRMED
        and booking.arrival <= today < booking.departure
    )


def checkin_rooms(booking):

    if not can_checkin(booking):
        return Room.objects.none()

    conflicting_bookings = Booking.objects.filter(
        status__in=[
            Booking.Status.CONFIRMED,
            Booking.Status.CHECKED_IN
        ],
        arrival__lt=booking.departure,
        departure__gt=booking.arrival
    ).exclude(pk=booking.pk)

    return Room.objects.filter(
        room_type_id=booking.room.room_type_id,
        status=Room.Status.FREE,
        active=True
    ).exclude(
        pk__in=conflicting_bookings.values('room_id')
    ).order_by('number')


def requires_guest_document(booking):

    return not (
        booking.precheckin_at
        and booking.guest.document_data
        and booking.guest.consent_at
    )

@transaction.atomic
def complete_checkin(
    booking_id,
    room_id,
    actor,
    document_verified,
    document_data=None
):

    if actor.role != User.Role.ADMIN:
        raise ValidationError(
            'Заселение доступно только администратору.'
        )

    initial_booking = Booking.objects.get(
        pk=booking_id
    )

    rooms = {
        room.pk: room
        for room in Room.objects.select_for_update().filter(
            pk__in=[
                initial_booking.room_id,
                room_id
            ]
        ).order_by('pk')
    }

    booking = Booking.objects.select_for_update().get(
        pk=booking_id
    )

    if booking.room_id != initial_booking.room_id:
        raise ValidationError(
            'Бронирование было изменено. Повторите попытку.'
        )

    if not can_checkin(booking):
        raise ValidationError(
            'Заселение недоступно.'
        )

    if room_id not in rooms:

        raise ValidationError(
            'Выбранный номер не найден.'
        )

    room = rooms[room_id]

    if not checkin_rooms(booking).filter(
        pk=room.pk
    ).exists():

        raise ValidationError(
            'Выбранный номер недоступен для заселения.'
        )

    if not document_verified:
        raise ValidationError(
            'Необходимо подтвердить проверку документа гостя.'
        )

    guest = Guest.objects.select_for_update().get(
        pk=booking.guest_id
    )

    if document_data is not None:

        save_guest_document(
            guest,
            document_data
        )

    else:

        if not (
            booking.precheckin_at
            and guest.document_data
            and guest.consent_at
        ):

            raise ValidationError(
                'Необходимо заполнить данные гостя.'
            )

        decrypt_document(guest.document_data)

    booking.room = room
    booking.status = Booking.Status.CHECKED_IN
    booking.checkin_at = timezone.now()
    booking.checked_in_by = actor

    booking.save(update_fields=[
        'room',
        'status',
        'checkin_at',
        'checked_in_by'
    ])

    record_room_status(
        room,
        Room.Status.OCCUPIED,
        actor
    )

    booking.tasks.filter(
        service__isnull=False,
        status__in=[
            Task.Status.CREATED,
            Task.Status.IN_PROGRESS
        ]
    ).update(
        room=room
    )

    return booking