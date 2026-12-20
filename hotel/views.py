from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.core.exceptions import ValidationError
from django.contrib import messages

from .models import User, Guest, Room
from .forms import (
    RegistrationForm,
    RoomTypeForm,
    RoomForm,
    RoomStatusForm
)
from .decorators import role_required
from .services.inventory import change_room_status


def register(request):

    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        form = RegistrationForm(request.POST)

        if form.is_valid():
            try:
                with transaction.atomic():
                    user = form.save(commit=False)
                    user.role = User.Role.GUEST
                    user.save()

                    Guest.objects.create(
                        user=user,
                        full_name=form.cleaned_data['full_name'],
                        email=user.email
                    )

            except IntegrityError:
                form.add_error(
                    'email',
                    'Не удалось создать пользователя'
                )

            else:
                login(request, user)
                return redirect('home')

    else:
        form = RegistrationForm()

    return render(
        request,
        'hotel/register.html',
        {'form': form}
    )


@login_required
def home(request):

    dashboards = {
        User.Role.GUEST: 'guest_dashboard',
        User.Role.ADMIN: 'admin_dashboard',
        User.Role.MANAGER: 'manager_dashboard',
        User.Role.STAFF: 'staff_dashboard'
    }

    return redirect(dashboards[request.user.role])


@role_required(User.Role.GUEST)
def guest_dashboard(request):
    return render(request, 'hotel/dashboard.html', {
        'title': 'Личный кабинет гостя'
    })


@role_required(User.Role.ADMIN)
def admin_dashboard(request):
    return render(request, 'hotel/dashboard.html', {
        'title': 'Панель администратора'
    })


@role_required(User.Role.MANAGER)
def manager_dashboard(request):
    return render(request, 'hotel/dashboard.html', {
        'title': 'Панель менеджера'
    })


@role_required(User.Role.STAFF)
def staff_dashboard(request):
    return render(request, 'hotel/dashboard.html', {
        'title': 'Панель сотрудника обслуживания'
    })

@role_required(User.Role.ADMIN)
def room_list(request):

    rooms = Room.objects.select_related(
        'room_type'
    ).annotate(
        last_change=Max('history__changed_at')
    )

    return render(request, 'hotel/room_list.html', {
        'rooms': rooms
    })


@role_required(User.Role.ADMIN)
def room_type_create(request):

    form = RoomTypeForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        form.save()

        messages.success(
            request, 'Категория успешно создана.'
        )

        return redirect('room_list')

    return render(request, 'hotel/form.html', {
        'form': form,
        'title': 'Добавление категории номера'
    })


@role_required(User.Role.ADMIN)
def room_create(request):

    form = RoomForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        form.save()

        messages.success(
            request, 'Номер успешно добавлен.'
        )

        return redirect('room_list')

    return render(request, 'hotel/form.html', {
        'form': form,
        'title': 'Добавление номера'
    })


@role_required(User.Role.ADMIN)
def room_detail(request, room_id):

    room = get_object_or_404(Room, pk=room_id)

    form = RoomStatusForm(
        request.POST or None,
        initial={'status': room.status}
    )

    if request.method == 'POST' and form.is_valid():

        try:
            change_room_status(
                room.pk,
                form.cleaned_data['status'],
                request.user
            )

        except ValidationError as error:
            form.add_error('status', error)

        else:
            messages.success(
                request, 'Статус номера успешно изменён.'
            )

            return redirect('room_detail', room_id=room.pk)

    history = room.history.select_related('actor')

    return render(request, 'hotel/room_detail.html', {
        'room': room,
        'form': form,
        'history': history
    })