from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone

from ..models import Rate, RoomType


def expire_rates():

    return Rate.objects.filter(
        active=True,
        valid_to__lte=timezone.localdate()
    ).update(active=False)


def validate_rate_period(
    room_type_id,
    valid_from,
    valid_to,
    exclude_id=None
):

    if valid_to <= timezone.localdate():
        raise ValidationError(
            'Дата окончания должна быть позже сегодняшней даты.'
        )

    if valid_from >= valid_to:
        raise ValidationError(
            'Дата окончания должна быть позже даты начала.'
        )

    conflicts = Rate.objects.filter(
        room_type_id=room_type_id,
        active=True,
        valid_from__lt=valid_to,
        valid_to__gt=max(valid_from, timezone.localdate())
    )

    if exclude_id is not None:
        conflicts = conflicts.exclude(pk=exclude_id)

    conflict = conflicts.first()

    if conflict:
        raise ValidationError(
            f'Период пересекается с действующим тарифом '
            f'«{conflict.name}» этой категории.'
        )


def find_rate(room_type_id, arrival, departure):

    expire_rates()

    if arrival >= departure:
        raise ValidationError(
            'Дата выезда должна быть позже даты заезда.'
        )

    return Rate.objects.filter(
        room_type_id=room_type_id,
        active=True,
        valid_from__lte=arrival,
        valid_to__gte=departure
    ).order_by('-valid_from', '-pk').first()


def calculate_total(rate, arrival, departure):

    if arrival >= departure:
        raise ValidationError(
            'Некорректные даты проживания.'
        )

    nights = (departure - arrival).days

    return rate.night_price * nights


@transaction.atomic
def create_rate(data):

    RoomType.objects.select_for_update().get(
        pk=data['room_type'].pk
    )

    validate_rate_period(
        data['room_type'].pk,
        data['valid_from'],
        data['valid_to']
    )

    return Rate.objects.create(**data)


@transaction.atomic
def replace_rate(rate_id, data):

    initial_rate = Rate.objects.get(pk=rate_id)

    category_ids = {
        initial_rate.room_type_id,
        data['room_type'].pk
    }

    list(
        RoomType.objects.select_for_update()
        .filter(pk__in=category_ids)
        .order_by('pk')
    )

    old_rate = Rate.objects.select_for_update().get(pk=rate_id)

    if not old_rate.active:
        raise ValidationError(
            'Этот тариф уже неактивен.'
        )

    if old_rate.valid_to <= timezone.localdate():
        raise ValidationError(
            'Срок действия тарифа уже истёк.'
        )

    validate_rate_period(
        data['room_type'].pk,
        data['valid_from'],
        data['valid_to'],
        exclude_id=old_rate.pk
    )

    new_rate = Rate.objects.create(**data)

    old_rate.active = False
    old_rate.save(update_fields=['active'])

    return new_rate