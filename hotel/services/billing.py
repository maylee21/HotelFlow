from uuid import uuid4
from django.db import transaction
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

@transaction.atomic
def full_refund(booking):

    payments = Payment.objects.select_for_update().filter(
        booking=booking,
        status=Payment.Status.PAID
    )

    for payment in payments:

        payment.status = Payment.Status.REFUNDED
        payment.refunded_at = timezone.now()

        payment.save(update_fields=[
            'status',
            'refunded_at'
        ])