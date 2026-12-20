from django.db import transaction
from django.core.exceptions import ValidationError

from ..models import Room, RoomStatusHistory, Booking, User


def record_room_status(room, new_status, actor):

    old_status = room.status

    if old_status == new_status:
        return

    room.status = new_status
    room.save(update_fields=['status'])

    RoomStatusHistory.objects.create(
        room=room,
        actor=actor,
        old_status=old_status,
        new_status=new_status
    )


@transaction.atomic
def change_room_status(room_id, new_status, actor):

    if actor.role != User.Role.ADMIN:
        raise ValidationError(
            'Недостаточно прав для изменения статуса.'
        )

    room = Room.objects.select_for_update().get(pk=room_id)

    active_bookings = Booking.objects.filter(
        room=room,
        status__in=[
            Booking.Status.CONFIRMED,
            Booking.Status.CHECKED_IN
        ]
    )

    if active_bookings.filter(
        status=Booking.Status.CHECKED_IN
    ).exists():
        raise ValidationError(
            'Нельзя изменить статус заселённого номера.'
        )

    if (
        new_status in [Room.Status.FREE, Room.Status.REPAIR]
        and active_bookings.exists()
    ):
        raise ValidationError(
            'У номера есть активное бронирование.'
        )

    if new_status not in [
        Room.Status.FREE,
        Room.Status.CLEANING,
        Room.Status.REPAIR
    ]:
        raise ValidationError(
            'Недопустимый статус номера.'
        )

    record_room_status(room, new_status, actor)