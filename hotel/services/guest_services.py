from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import Booking, Room, Service, Task

from .reservations import service_deadline


def can_order_services(booking):

    if booking.status == Booking.Status.CHECKED_IN:
        return True

    return (
        booking.status == Booking.Status.CONFIRMED
        and booking.departure > timezone.localdate()
    )


@transaction.atomic
def order_service(booking_id, actor, service_id, quantity):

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

    if booking.guest.user_id != actor.pk:
        raise ValidationError(
            'Это бронирование принадлежит другому гостю.'
        )

    if not can_order_services(booking):
        raise ValidationError(
            'Заказ дополнительных услуг недоступен.'
        )

    if not isinstance(quantity, int) or not 1 <= quantity <= 10:
        raise ValidationError(
            'Количество должно быть от 1 до 10.'
        )

    service = Service.objects.select_for_update().filter(
        pk=service_id,
        active=True
    ).first()

    if service is None:
        raise ValidationError(
            'Выбранная услуга недоступна.'
        )

    if Task.objects.filter(
        booking=booking,
        service=service,
        status__in=[
            Task.Status.CREATED,
            Task.Status.IN_PROGRESS
        ]
    ).exists():

        raise ValidationError(
            'У вас уже есть незавершённый заказ этой услуги.'
        )

    task = Task.objects.create(
        booking=booking,
        room=room,
        service=service,
        kind=Task.Kind.DELIVERY,
        status=Task.Status.CREATED,
        description=f'Подготовить услугу: {service.name}',
        due_at=service_deadline(booking),
        quantity=quantity,
        unit_price=service.price
    )

    return task