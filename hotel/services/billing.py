from uuid import uuid4

from django.utils import timezone

from ..models import Payment


def simulate_payment(booking, idempotency_key):

    if booking.total_amount == 0:
        return None

    return Payment.objects.create(
        booking=booking,
        amount=booking.total_amount,
        method=Payment.Method.ONLINE,
        status=Payment.Status.PAID,
        provider_ref=f'sim-{uuid4().hex}',
        idempotency_key=idempotency_key,
        paid_at=timezone.now()
    )