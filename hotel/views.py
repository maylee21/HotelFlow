from datetime import date
from uuid import uuid4

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.core.exceptions import ValidationError
from django.core import signing
from django.contrib import messages
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import User, Guest, Room, Rate, Booking, Task
from .forms import (
    RegistrationForm,
    RoomTypeForm,
    RoomForm,
    RoomStatusForm,
    RateForm,
    RoomSearchForm,
    PrecheckinForm,
    ServiceOrderForm,
    CheckinForm,
    CheckoutForm,
    TaskAssignmentForm,
    OTABookingForm
)
from .decorators import role_required
from .services.inventory import change_room_status
from .services.pricing import replace_rate, create_rate, expire_rates
from .services.reservations import (
    search_rooms,
    quote_room,
    quote_snapshot,
    create_direct_booking,
    cancellation_deadline,
    can_cancel_booking,
    cancel_booking,
    booking_snapshot,
    change_booking_dates
)

from django.views.decorators.cache import never_cache

from .services.precheckin import (
    can_precheckin,
    complete_precheckin
)

from .services.guest_services import (
    can_order_services,
    order_service
)

from .services.encryption import decrypt_document

from .services.checkin import (
    can_checkin,
    requires_guest_document,
    complete_checkin
)

from .services.checkout import (
    can_checkout,
    unfinished_service_tasks,
    complete_checkout
)

from .services.tasks import (
    OPEN_TASK_STATUSES,
    is_task_overdue,
    assign_task,
    change_task_status
)

from .services.ota import (
    create_ota_booking,
    can_cancel_ota,
    cancel_ota_booking
)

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

@role_required(User.Role.GUEST)
def booking_checkout(request, room_id):

    room = get_object_or_404(Room, pk=room_id)

    if request.method == 'POST':

        try:
            data = signing.loads(
                request.POST.get('token', ''),
                salt='hotelflow.checkout',
                max_age=1800
            )

            if (
                data['user_id'] != request.user.pk
                or data['room_id'] != room.pk
            ):
                raise ValueError

            arrival = date.fromisoformat(data['arrival'])
            departure = date.fromisoformat(data['departure'])

        except (signing.BadSignature, ValueError, KeyError, TypeError):

            messages.error(
                request,
                'Запрос недействителен. Выполните поиск повторно.'
            )

            return redirect('room_search')

        if request.POST.get('action') != 'pay':

            messages.error(
                request,
                'Оплата не выполнена. Бронирование не создано.'
            )

            return redirect('room_search')

        guest = get_object_or_404(
            Guest,
            user=request.user
        )

        try:
            booking = create_direct_booking(
                guest=guest,
                room_id=room.pk,
                arrival=arrival,
                departure=departure,
                expected_quote=data['quote'],
                idempotency_key=data['payment_key']
            )

        except ValidationError as error:

            messages.error(request, ' '.join(error.messages))

            return redirect('room_search')

        except IntegrityError:

            messages.error(
                request,
                'Не удалось создать бронирование. '
                'Выполните поиск повторно.'
            )

            return redirect('room_search')

        messages.success(
            request, 'Бронирование успешно подтверждено.'
        )

        return redirect(
            'booking_detail',
            booking_id=booking.pk
        )

    form = RoomSearchForm(request.GET)

    if not form.is_valid():

        messages.error(
            request, 'Выберите корректные даты проживания.'
        )

        return redirect('room_search')

    arrival = form.cleaned_data['arrival']
    departure = form.cleaned_data['departure']

    try:
        quote = quote_room(room, arrival, departure)

    except ValidationError as error:

        messages.error(request, ' '.join(error.messages))

        return redirect('room_search')

    token = signing.dumps(
        {
            'user_id': request.user.pk,
            'room_id': room.pk,
            'arrival': arrival.isoformat(),
            'departure': departure.isoformat(),
            'quote': quote_snapshot(quote),
            'payment_key': uuid4().hex
        },
        salt='hotelflow.checkout'
    )

    return render(request, 'hotel/booking_checkout.html', {
        'room': room,
        'arrival': arrival,
        'departure': departure,
        'quote': quote,
        'token': token
    })

@role_required(User.Role.GUEST)
def booking_list(request):

    bookings = Booking.objects.filter(
        guest__user=request.user
    ).select_related(
        'room', 'room__room_type'
    ).order_by('-created_at')

    return render(request, 'hotel/booking_list.html', {
        'bookings': bookings
    })


@role_required(User.Role.GUEST)
def booking_detail(request, booking_id):

    booking = get_object_or_404(
        Booking,
        pk=booking_id,
        guest__user=request.user
    )

    segments = booking.rate_segments.select_related('rate')
    payments = booking.payments.order_by('-created_at')

    return render(request, 'hotel/booking_detail.html', {
        'booking': booking,
        'segments': segments,
        'payments': payments,
        'cancellation_deadline': cancellation_deadline(booking),
        'can_cancel': can_cancel_booking(booking),
        'can_precheckin': can_precheckin(booking),
        'can_order_services': can_order_services(booking),
        'has_service_orders': booking.tasks.filter(
            service__isnull=False
        ).exists()
    })

@role_required(User.Role.GUEST)
def booking_cancel(request, booking_id):

    booking = get_object_or_404(
        Booking,
        pk=booking_id,
        guest__user=request.user
    )

    if not can_cancel_booking(booking):

        messages.error(
            request,
            'Отмена бронирования недоступна.'
        )

        return redirect(
            'booking_detail',
            booking_id=booking.pk
        )

    if request.method == 'POST':

        try:
            cancel_booking(
                booking.pk,
                request.user
            )

        except ValidationError as error:

            messages.error(
                request,
                ' '.join(error.messages)
            )

        else:

            messages.success(
                request,
                'Бронирование отменено. Возврат средств выполнен в тестовом режиме.'
            )

        return redirect(
            'booking_detail',
            booking_id=booking.pk
        )

    return render(request, 'hotel/booking_cancel.html', {
        'booking': booking
    })

@role_required(User.Role.GUEST)
def booking_change(request, booking_id):

    booking = get_object_or_404(
        Booking,
        pk=booking_id,
        guest__user=request.user
    )

    if not can_cancel_booking(booking):

        messages.error(
            request,
            'Изменение бронирования недоступно.'
        )

        return redirect(
            'booking_detail',
            booking_id=booking.pk
        )

    if request.method == 'POST':

        try:
            data = signing.loads(
                request.POST.get('token', ''),
                salt='hotelflow.booking_change',
                max_age=1800
            )

            if (
                data['user_id'] != request.user.pk
                or data['booking_id'] != booking.pk
            ):
                raise ValidationError(
                    'Недействительное подтверждение.'
                )

            change_booking_dates(
                booking.pk,
                request.user,
                date.fromisoformat(data['arrival']),
                date.fromisoformat(data['departure']),
                data['booking'],
                data['quote'],
                data['payment_key']
            )

        except signing.BadSignature:

            messages.error(
                request,
                'Время подтверждения истекло или данные недействительны.'
            )

        except ValidationError as error:

            messages.error(
                request,
                ' '.join(error.messages)
            )

        except IntegrityError:

            messages.error(
                request,
                'Не удалось изменить бронирование.'
            )

        else:

            messages.success(
                request,
                'Даты бронирования успешно изменены.'
            )

            return redirect(
                'booking_detail',
                booking_id=booking.pk
            )

        return redirect(
            'booking_change',
            booking_id=booking.pk
        )

    form = RoomSearchForm(
        request.GET or None,
        initial={
            'arrival': booking.arrival,
            'departure': booking.departure
        }
    )

    quote = None
    token = None
    difference = None
    difference_amount = None

    if form.is_bound and form.is_valid():

        arrival = form.cleaned_data['arrival']
        departure = form.cleaned_data['departure']

        try:

            if (
                arrival == booking.arrival
                and departure == booking.departure
            ):
                raise ValidationError(
                    'Выбранные даты совпадают с текущими.'
                )

            quote = quote_room(
                booking.room,
                arrival,
                departure,
                exclude_booking_id=booking.pk
            )

        except ValidationError as error:

            form.add_error(None, error)

        else:

            difference = quote['total'] - booking.total_amount
            difference_amount = abs(difference)

            token = signing.dumps({
                'user_id': request.user.pk,
                'booking_id': booking.pk,
                'arrival': arrival.isoformat(),
                'departure': departure.isoformat(),
                'booking': booking_snapshot(booking),
                'quote': quote_snapshot(quote),
                'payment_key': uuid4().hex
            }, salt='hotelflow.booking_change')

    return render(request, 'hotel/booking_change.html', {
        'booking': booking,
        'form': form,
        'quote': quote,
        'token': token,
        'difference': difference,
        'difference_amount': difference_amount
    })

@role_required(User.Role.GUEST)
@never_cache
def booking_precheckin(request, booking_id):

    booking = get_object_or_404(
        Booking,
        pk=booking_id,
        guest__user=request.user
    )

    if not can_precheckin(booking):

        messages.error(
            request,
            'Онлайн-регистрация недоступна.'
        )

        return redirect(
            'booking_detail',
            booking_id=booking.pk
        )

    form = PrecheckinForm(
        request.POST or None,
        instance=booking.guest
    )

    if request.method == 'POST' and form.is_valid():

        try:

            complete_precheckin(
                booking.pk,
                request.user,
                form.cleaned_data
            )

        except ValidationError as error:

            form.add_error(None, error)

        else:

            messages.success(
                request,
                'Онлайн-регистрация успешно пройдена.'
            )

            return redirect(
                'booking_detail',
                booking_id=booking.pk
            )

    return render(request, 'hotel/booking_precheckin.html', {
        'booking': booking,
        'form': form
    })

@role_required(User.Role.GUEST)
def booking_services(request, booking_id):

    booking = get_object_or_404(
        Booking,
        pk=booking_id,
        guest__user=request.user
    )

    can_order = can_order_services(booking)

    form = ServiceOrderForm(request.POST or None)

    if request.method == 'POST':

        if not can_order:

            messages.error(
                request,
                'Заказ дополнительных услуг недоступен.'
            )

            return redirect(
                'booking_services',
                booking_id=booking.pk
            )

        if form.is_valid():

            try:

                order_service(
                    booking.pk,
                    request.user,
                    form.cleaned_data['service'].pk,
                    form.cleaned_data['quantity']
                )

            except ValidationError as error:

                form.add_error(None, error)

            else:

                messages.success(
                    request,
                    'Услуга успешно заказана.'
                )

                return redirect(
                    'booking_services',
                    booking_id=booking.pk
                )

    tasks = booking.tasks.filter(
        service__isnull=False
    ).select_related('service').order_by('created_at')

    orders = []

    for task in tasks:

        orders.append({
            'task': task,
            'amount': task.quantity * task.unit_price
        })

    total = sum(
        order['amount']
        for order in orders
        if order['task'].status != 'cancelled'
    )

    return render(request, 'hotel/booking_services.html', {
        'booking': booking,
        'form': form,
        'can_order': can_order,
        'orders': orders,
        'total': total
    })

@role_required(User.Role.ADMIN)
def admin_booking_list(request):

    bookings = Booking.objects.select_related(
        'guest',
        'room',
        'room__room_type'
    ).order_by('arrival', 'pk')

    return render(request, 'hotel/admin_booking_list.html', {
        'bookings': bookings
    })


@role_required(User.Role.ADMIN)
@never_cache
def admin_booking_detail(request, booking_id):

    booking = get_object_or_404(
        Booking.objects.select_related(
            'guest',
            'room',
            'room__room_type'
        ),
        pk=booking_id
    )

    document = None
    document_error = None

    if (
        (booking.precheckin_at or booking.checkin_at)
        and booking.guest.document_data
        and booking.status in [
            Booking.Status.CONFIRMED,
            Booking.Status.CHECKED_IN
        ]
    ):

        try:

            document = decrypt_document(
                booking.guest.document_data
            )

        except ValidationError as error:

            document_error = ' '.join(error.messages)

    tasks = booking.tasks.filter(
        service__isnull=False
    ).select_related('service')

    cleaning_tasks = booking.tasks.filter(
        kind=Task.Kind.CLEANING
    )

    return render(request, 'hotel/admin_booking_detail.html', {
        'booking': booking,
        'document': document,
        'document_error': document_error,
        'tasks': tasks,
        'can_checkin': can_checkin(booking),
        'can_checkout': can_checkout(booking),
        'cleaning_tasks': cleaning_tasks,
        'can_cancel_ota': can_cancel_ota(booking)
    })

@role_required(User.Role.ADMIN)
@never_cache
def booking_checkin(request, booking_id):

    booking = get_object_or_404(
        Booking,
        pk=booking_id
    )

    if not can_checkin(booking):

        messages.error(
            request,
            'Заселение недоступно.'
        )

        return redirect(
            'admin_booking_detail',
            booking_id=booking.pk
        )

    data = request.POST if request.method == 'POST' else None

    form = CheckinForm(
        data,
        booking=booking
    )

    document_form = None
    document = None
    document_error = None

    if requires_guest_document(booking):

        document_form = PrecheckinForm(
            data,
            instance=booking.guest
        )

    else:

        try:

            document = decrypt_document(
                booking.guest.document_data
            )

        except ValidationError as error:

            document_error = ' '.join(error.messages)

            document_form = PrecheckinForm(
                data,
                instance=booking.guest
            )

    if request.method == 'POST':

        form_valid = form.is_valid()

        document_valid = (
            document_form is None
            or document_form.is_valid()
        )

        if form_valid and document_valid:

            try:

                complete_checkin(
                    booking.pk,
                    form.cleaned_data['room'].pk,
                    request.user,
                    form.cleaned_data['document_verified'],
                    document_form.cleaned_data
                    if document_form is not None
                    else None
                )

            except ValidationError as error:

                form.add_error(None, error)

            except IntegrityError:

                form.add_error(
                    None,
                    'Не удалось выполнить заселение.'
                )

            else:

                messages.success(
                    request,
                    'Гость успешно заселён.'
                )

                return redirect(
                    'admin_booking_detail',
                    booking_id=booking.pk
                )

    return render(request, 'hotel/booking_checkin.html', {
        'booking': booking,
        'form': form,
        'document_form': document_form,
        'document': document,
        'document_error': document_error,
        'has_rooms': form.fields['room'].queryset.exists()
    })

@role_required(User.Role.ADMIN)
def admin_booking_checkout(request, booking_id):

    booking = get_object_or_404(
        Booking,
        pk=booking_id
    )

    if not can_checkout(booking):

        messages.error(
            request,
            'Выселение недоступно.'
        )

        return redirect(
            'admin_booking_detail',
            booking_id=booking.pk
        )

    pending_tasks = list(
        unfinished_service_tasks(
            booking
        ).select_related('service')
    )

    form = CheckoutForm(
        request.POST if request.method == 'POST' else None,
        has_unfinished=bool(pending_tasks)
    )

    if request.method == 'POST' and form.is_valid():

        try:

            complete_checkout(
                booking.pk,
                request.user,
                form.cleaned_data.get(
                    'confirm_unfinished',
                    False
                )
            )

        except ValidationError as error:

            form.add_error(None, error)

        except IntegrityError:

            form.add_error(
                None,
                'Не удалось выполнить выселение.'
            )

        else:

            messages.success(
                request,
                'Гость успешно выселен. Создана задача на уборку.'
            )

            return redirect(
                'admin_booking_detail',
                booking_id=booking.pk
            )

    return render(request, 'hotel/admin_booking_checkout.html', {
        'booking': booking,
        'form': form,
        'pending_tasks': pending_tasks
    })

@role_required(User.Role.ADMIN)
def admin_task_list(request):

    tasks = Task.objects.select_related(
        'room',
        'assignee',
        'booking',
        'service'
    ).order_by('due_at', 'pk')

    for task in tasks:

        task.is_overdue = is_task_overdue(task)

        task.can_assign = (
            task.status in OPEN_TASK_STATUSES
        )

    return render(request, 'hotel/admin_task_list.html', {
        'tasks': tasks
    })


@role_required(User.Role.ADMIN)
def admin_task_assign(request, task_id):

    task = get_object_or_404(
        Task,
        pk=task_id
    )

    if task.status not in OPEN_TASK_STATUSES:

        messages.error(
            request,
            'Назначение этой задачи недоступно.'
        )

        return redirect('admin_task_list')

    form = TaskAssignmentForm(
        request.POST or None,
        initial={
            'assignee': task.assignee_id
        }
    )

    if request.method == 'POST' and form.is_valid():

        try:

            assign_task(
                task.pk,
                form.cleaned_data['assignee'].pk,
                request.user
            )

        except ValidationError as error:

            form.add_error(None, error)

        else:

            messages.success(
                request,
                'Исполнитель задачи успешно назначен.'
            )

            return redirect('admin_task_list')

    return render(request, 'hotel/admin_task_assign.html', {
        'task': task,
        'form': form
    })

@role_required(User.Role.STAFF)
def staff_task_list(request):

    tasks = Task.objects.filter(
        assignee=request.user
    ).select_related(
        'room',
        'service'
    ).order_by('due_at', 'pk')

    for task in tasks:

        task.is_overdue = is_task_overdue(task)

    return render(request, 'hotel/staff_task_list.html', {
        'tasks': tasks
    })


@role_required(User.Role.STAFF)
@require_POST
def staff_task_status(request, task_id):

    task = get_object_or_404(
        Task,
        pk=task_id,
        assignee=request.user
    )

    try:

        change_task_status(
            task.pk,
            request.user,
            request.POST.get('status')
        )

    except ValidationError as error:

        messages.error(
            request,
            ' '.join(error.messages)
        )

    else:

        messages.success(
            request,
            'Статус задачи успешно изменён.'
        )

    return redirect('staff_task_list')


@role_required(User.Role.ADMIN)
@never_cache
def admin_ota_create(request):

    form = OTABookingForm(
        request.POST or None
    )

    if request.method == 'POST' and form.is_valid():

        try:

            booking = create_ota_booking(
                request.user,
                form.cleaned_data['room'].pk,
                form.cleaned_data['arrival'],
                form.cleaned_data['departure'],
                form.cleaned_data['external_ref'],
                form.cleaned_data['full_name'],
                form.cleaned_data['email'],
                form.cleaned_data['phone']
            )

        except ValidationError as error:

            form.add_error(None, error)

        except IntegrityError:

            form.add_error(
                None,
                'Не удалось создать OTA-бронирование. '
                'Проверьте внешний идентификатор.'
            )

        else:

            messages.success(
                request,
                'OTA-бронирование успешно создано.'
            )

            return redirect(
                'admin_booking_detail',
                booking_id=booking.pk
            )

    return render(request, 'hotel/admin_ota_create.html', {
        'form': form
    })


@role_required(User.Role.ADMIN)
def admin_ota_cancel(request, booking_id):

    booking = get_object_or_404(
        Booking,
        pk=booking_id
    )

    if not can_cancel_ota(booking):

        messages.error(
            request,
            'Отмена OTA-бронирования недоступна.'
        )

        return redirect(
            'admin_booking_detail',
            booking_id=booking.pk
        )

    if request.method == 'POST':

        try:

            cancel_ota_booking(
                booking.pk,
                request.user
            )

        except ValidationError as error:

            messages.error(
                request,
                ' '.join(error.messages)
            )

        else:

            messages.success(
                request,
                'OTA-бронирование успешно отменено.'
            )

        return redirect(
            'admin_booking_detail',
            booking_id=booking.pk
        )

    return render(request, 'hotel/admin_ota_cancel.html', {
        'booking': booking
    })