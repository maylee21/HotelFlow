from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import User, Booking, Room, Task

from .inventory import record_room_status


def can_checkout(booking):

    return booking.status == Booking.Status.CHECKED_IN


def unfinished_service_tasks(booking):

    return booking.tasks.filter(
        service__isnull=False,
        status__in=[
            Task.Status.CREATED,
            Task.Status.IN_PROGRESS
        ]
    )

@transaction.atomic
def complete_checkout(
    booking_id,
    actor,
    confirm_unfinished=False
):

    if actor.role != User.Role.ADMIN:
        raise ValidationError(
            'Выселение доступно только администратору.'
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

    if not can_checkout(booking):
        raise ValidationError(
            'Выселение недоступно.'
        )

    if room.status != Room.Status.OCCUPIED:
        raise ValidationError(
            'Номер не находится в статусе «Занят».'
        )

    pending_tasks = unfinished_service_tasks(
        booking
    ).select_for_update()

    if pending_tasks.exists():

        if not confirm_unfinished:

            raise ValidationError(
                'Имеются незавершённые услуги. '
                'Необходимо подтвердить их отмену.'
            )

        pending_tasks.update(
            status=Task.Status.CANCELLED
        )

    now = timezone.now()

    booking.status = Booking.Status.COMPLETED
    booking.checkout_at = now
    booking.checked_out_by = actor

    booking.save(update_fields=[
        'status',
        'checkout_at',
        'checked_out_by'
    ])

    record_room_status(
        room,
        Room.Status.CLEANING,
        actor
    )

    Task.objects.create(
        booking=booking,
        room=room,
        kind=Task.Kind.CLEANING,
        status=Task.Status.CREATED,
        description='Уборка номера после выселения гостя',
        due_at=now + timedelta(hours=2)
    )

    return booking