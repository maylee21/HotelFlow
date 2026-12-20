from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.core.exceptions import ValidationError
from django.contrib import messages
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import User, Guest, Room, Rate
from .forms import (
    RegistrationForm,
    RoomTypeForm,
    RoomForm,
    RoomStatusForm,
    RateForm,
    RoomSearchForm
)
from .decorators import role_required
from .services.inventory import change_room_status
from .services.pricing import replace_rate, create_rate, expire_rates
from .services.reservations import search_rooms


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

@role_required(User.Role.MANAGER)
def rate_list(request):

    expire_rates()

    rates = Rate.objects.select_related(
        'room_type'
    ).order_by('-active', '-valid_from')

    return render(request, 'hotel/rate_list.html', {
        'rates': rates
    })


@role_required(User.Role.MANAGER)
def rate_create(request):

    form = RateForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():

        try:
            create_rate(form.cleaned_data)

        except ValidationError as error:
            form.add_error(None, error)

        else:
            messages.success(
                request, 'Тариф успешно создан.'
            )

            return redirect('rate_list')

    return render(request, 'hotel/form.html', {
        'form': form,
        'title': 'Создание тарифа',
        'back_url': reverse('rate_list')
    })

@role_required(User.Role.MANAGER)
def rate_edit(request, rate_id):

    expire_rates()

    rate = get_object_or_404(Rate, pk=rate_id, active=True)

    form = RateForm(request.POST or None, instance=rate)

    if request.method == 'POST' and form.is_valid():

        try:
            replace_rate(
                rate_id,
                form.cleaned_data
            )

        except ValidationError as error:
            form.add_error(None, error)

        else:
            messages.success(
                request, 'Новая версия тарифа сохранена.'
            )

            return redirect('rate_list')

    return render(request, 'hotel/form.html', {
        'form': form,
        'title': 'Изменение тарифа',
        'back_url': reverse('rate_list')
    })


@role_required(User.Role.MANAGER)
@require_POST
def rate_deactivate(request, rate_id):

    rate = get_object_or_404(Rate, pk=rate_id)

    rate.active = False
    rate.save(update_fields=['active'])

    messages.success(
        request, 'Тариф деактивирован.'
    )

    return redirect('rate_list')

@role_required(User.Role.GUEST)
def room_search(request):

    form = RoomSearchForm(request.GET or None)

    results = []
    searched = False

    if form.is_bound and form.is_valid():

        results = search_rooms(
            form.cleaned_data['arrival'],
            form.cleaned_data['departure']
        )

        searched = True

    return render(request, 'hotel/room_search.html', {
        'form': form,
        'results': results,
        'searched': searched
    })