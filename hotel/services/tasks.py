from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import User, Booking, Room, Task

from .inventory import record_room_status


OPEN_TASK_STATUSES = [
    Task.Status.CREATED,
    Task.Status.IN_PROGRESS
]


def is_task_overdue(task):

    return (
        task.status in OPEN_TASK_STATUSES
        and task.due_at is not None
        and task.due_at < timezone.now()
    )


def lock_task(task_id):

    initial_task = Task.objects.get(
        pk=task_id
    )

    room = Room.objects.select_for_update().get(
        pk=initial_task.room_id
    )

    task = Task.objects.select_for_update().get(
        pk=task_id
    )

    if task.room_id != room.pk:

        raise ValidationError(
            'Задача была изменена. Повторите попытку.'
        )

    return room, task

@transaction.atomic
def assign_task(task_id, staff_id, actor):

    if actor.role != User.Role.ADMIN:

        raise ValidationError(
            'Назначать задачи может только администратор.'
        )

    room, task = lock_task(task_id)

    if task.status not in OPEN_TASK_STATUSES:

        raise ValidationError(
            'Назначение завершённой или отменённой задачи недоступно.'
        )

    staff = User.objects.filter(
        pk=staff_id,
        role=User.Role.STAFF,
        is_active=True
    ).first()

    if staff is None:

        raise ValidationError(
            'Выбранный сотрудник недоступен.'
        )

    if task.assignee_id == staff.pk:
        return task

    task.assignee = staff
    task.status = Task.Status.CREATED

    task.save(update_fields=[
        'assignee',
        'status'
    ])

    return task

@transaction.atomic
def change_task_status(task_id, actor, new_status):

    if actor.role != User.Role.STAFF:

        raise ValidationError(
            'Выполнять задачи может только сотрудник.'
        )

    room, task = lock_task(task_id)

    if task.assignee_id != actor.pk:

        raise ValidationError(
            'Эта задача назначена другому сотруднику.'
        )

    allowed_transitions = {
        Task.Status.CREATED: [
            Task.Status.IN_PROGRESS
        ],
        Task.Status.IN_PROGRESS: [
            Task.Status.COMPLETED
        ]
    }

    if new_status not in allowed_transitions.get(
        task.status, []
    ):

        raise ValidationError(
            'Недопустимое изменение статуса задачи.'
        )

    task.status = new_status

    if new_status == Task.Status.COMPLETED:

        task.completed_at = timezone.now()

    task.save(update_fields=[
        'status',
        'completed_at'
    ])

    if (
        task.kind == Task.Kind.CLEANING
        and new_status == Task.Status.COMPLETED
        and room.status == Room.Status.CLEANING
    ):

        has_other_cleaning_tasks = Task.objects.filter(
            room=room,
            kind=Task.Kind.CLEANING,
            status__in=OPEN_TASK_STATUSES
        ).exclude(pk=task.pk).exists()

        has_checked_in_guest = Booking.objects.filter(
            room=room,
            status=Booking.Status.CHECKED_IN
        ).exists()

        if not has_other_cleaning_tasks and not has_checked_in_guest:

            record_room_status(
                room,
                Room.Status.FREE,
                actor
            )

    return task