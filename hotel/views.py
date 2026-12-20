from django.shortcuts import render, redirect
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction

from .models import User, Guest
from .forms import RegistrationForm
from .decorators import role_required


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