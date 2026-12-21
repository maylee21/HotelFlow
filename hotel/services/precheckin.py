from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import Booking, Guest, Room
from .encryption import encrypt_document


def can_precheckin(booking):

    return (
        booking.status == Booking.Status.CONFIRMED
        and booking.arrival > timezone.localdate()
    )


@transaction.atomic
def complete_precheckin(booking_id, actor, data):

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

    if not can_precheckin(booking):
        raise ValidationError(
            'Онлайн-регистрация недоступна.'
        )

    if not data.get('consent'):
        raise ValidationError(
            'Необходимо согласие на обработку персональных данных.'
        )

    guest = Guest.objects.select_for_update().get(
        pk=booking.guest_id
    )

    now = timezone.now()

    guest.full_name = data['full_name']
    guest.email = data['email']
    guest.phone = data['phone']

    guest.document_data = encrypt_document({
        'series': data['passport_series'],
        'number': data['passport_number']
    })

    guest.consent_at = now

    guest.save(update_fields=[
        'full_name',
        'email',
        'phone',
        'document_data',
        'consent_at'
    ])

    booking.precheckin_at = now

    booking.save(update_fields=[
        'precheckin_at'
    ])

    return booking