from django import forms
from django.contrib.auth.forms import (
    UserCreationForm,
    AuthenticationForm
)
from .services.pricing import validate_rate_period
from .models import User, RoomType, Room, Rate, Guest, Service, Booking
from .services.reservations import validate_booking_dates

from .services.checkin import checkin_rooms

class RegistrationForm(UserCreationForm):

    full_name = forms.CharField(
        label='ФИО',
        max_length=150
    )

    class Meta:
        model = User
        fields = (
            'email',
            'full_name',
            'password1',
            'password2'
        )

    def clean_email(self):
        email = self.cleaned_data['email'].lower()

        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                'Пользователь с таким email уже существует'
            )

        return email


class LoginForm(AuthenticationForm):

    def clean_username(self):
        return self.cleaned_data['username'].lower()

class RoomTypeForm(forms.ModelForm):

    class Meta:
        model = RoomType
        fields = ['name', 'capacity', 'description']

        labels = {
            'name': 'Название категории',
            'capacity': 'Вместимость',
            'description': 'Описание'
        }


class RoomForm(forms.ModelForm):

    class Meta:
        model = Room
        fields = ['number', 'room_type', 'active']

        labels = {
            'number': 'Номер комнаты',
            'room_type': 'Категория',
            'active': 'В эксплуатации'
        }


class RoomStatusForm(forms.Form):

    status = forms.ChoiceField(
        label='Новый статус',
        choices=[
            (Room.Status.FREE, 'Свободен'),
            (Room.Status.CLEANING, 'Уборка'),
            (Room.Status.REPAIR, 'Ремонт')
        ]
    )

class RateForm(forms.ModelForm):

    class Meta:
        model = Rate

        fields = [
            'room_type',
            'name',
            'night_price',
            'valid_from',
            'valid_to',
            'free_cancel_hours'
        ]

        labels = {
            'room_type': 'Категория номера',
            'name': 'Название тарифа',
            'night_price': 'Стоимость за ночь, ₽',
            'valid_from': 'Дата начала действия',
            'valid_to': 'Дата окончания действия',
            'free_cancel_hours': 'Бесплатная отмена за (часов)'
        }

        widgets = {
            'valid_from': forms.DateInput(
                format='%Y-%m-%d',
                attrs={'type': 'date'}
            ),
            'valid_to': forms.DateInput(
                format='%Y-%m-%d',
                attrs={'type': 'date'}
            )
        }

    def clean(self):

        data = super().clean()

        room_type = data.get('room_type')
        valid_from = data.get('valid_from')
        valid_to = data.get('valid_to')

        if room_type and valid_from and valid_to:
            validate_rate_period(
                room_type.pk,
                valid_from,
                valid_to,
                exclude_id=self.instance.pk
            )

        return data

class RoomSearchForm(forms.Form):

    arrival = forms.DateField(
        label='Дата заезда',
        widget=forms.DateInput(
            attrs={'type': 'date'},
            format='%Y-%m-%d'
        )
    )

    departure = forms.DateField(
        label='Дата выезда',
        widget=forms.DateInput(
            attrs={'type': 'date'},
            format='%Y-%m-%d'
        )
    )

    def clean(self):

        data = super().clean()

        arrival = data.get('arrival')
        departure = data.get('departure')

        if arrival and departure:
            validate_booking_dates(arrival, departure)

        return data

class PrecheckinForm(forms.ModelForm):

    passport_series = forms.RegexField(
        regex=r'^[0-9]{4}$',
        label='Серия паспорта',
        error_messages={
            'invalid': 'Серия паспорта должна содержать 4 цифры.'
        }
    )

    passport_number = forms.RegexField(
        regex=r'^[0-9]{6}$',
        label='Номер паспорта',
        error_messages={
            'invalid': 'Номер паспорта должен содержать 6 цифр.'
        }
    )

    consent = forms.BooleanField(
        label='Согласие на обработку персональных данных',
        required=True
    )

    class Meta:

        model = Guest

        fields = [
            'full_name',
            'email',
            'phone',
            'passport_series',
            'passport_number',
            'consent'
        ]

        labels = {
            'full_name': 'ФИО',
            'email': 'Контактный email',
            'phone': 'Номер телефона'
        }

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.fields['full_name'].required = True
        self.fields['email'].required = True
        self.fields['phone'].required = True

    def clean_phone(self):

        phone = self.cleaned_data['phone']

        digits = ''.join(
            char for char in phone if char.isdigit()
        )

        if (
            not 7 <= len(digits) <= 15
            or any(
                char not in '0123456789+()- '
                for char in phone
            )
        ):
            raise forms.ValidationError(
                'Введите корректный номер телефона.'
            )

        return phone

class ServiceChoiceField(forms.ModelChoiceField):

    def label_from_instance(self, obj):

        return f'{obj.name} — {obj.price} ₽'


class ServiceOrderForm(forms.Form):

    service = ServiceChoiceField(
        queryset=Service.objects.filter(active=True),
        label='Дополнительная услуга'
    )

    quantity = forms.IntegerField(
        label='Количество',
        min_value=1,
        max_value=10,
        initial=1
    )

class CheckinRoomChoiceField(forms.ModelChoiceField):

    def label_from_instance(self, obj):

        return f'Номер {obj.number} — {obj.room_type.name}'


class CheckinForm(forms.Form):

    room = CheckinRoomChoiceField(
        queryset=Room.objects.none(),
        label='Номер для заселения'
    )

    document_verified = forms.BooleanField(
        label='Документ гостя проверен',
        required=True
    )

    def __init__(self, *args, booking, **kwargs):

        super().__init__(*args, **kwargs)

        rooms = checkin_rooms(booking)

        self.fields['room'].queryset = rooms

        if rooms.filter(pk=booking.room_id).exists():

            self.initial['room'] = booking.room_id

class CheckoutForm(forms.Form):

    confirm_checkout = forms.BooleanField(
        label='Подтверждаю выселение гостя',
        required=True
    )

    confirm_unfinished = forms.BooleanField(
        label='Подтверждаю отмену незавершённых услуг',
        required=True
    )

    def __init__(
        self,
        *args,
        has_unfinished=False,
        **kwargs
    ):

        super().__init__(*args, **kwargs)

        if not has_unfinished:

            self.fields.pop('confirm_unfinished')

class TaskAssignmentForm(forms.Form):

    assignee = forms.ModelChoiceField(
        queryset=User.objects.filter(
            role=User.Role.STAFF,
            is_active=True
        ).order_by('email'),
        label='Сотрудник'
    )

class OTABookingForm(RoomSearchForm):

    external_ref = forms.CharField(
        label='Внешний идентификатор бронирования',
        max_length=Booking._meta.get_field(
            'external_ref'
        ).max_length
    )

    full_name = forms.CharField(
        label='ФИО гостя',
        max_length=Guest._meta.get_field(
            'full_name'
        ).max_length
    )

    email = forms.EmailField(
        label='Контактный email'
    )

    phone = forms.CharField(
        label='Номер телефона',
        max_length=Guest._meta.get_field(
            'phone'
        ).max_length,
        required=False
    )

    room = CheckinRoomChoiceField(
        queryset=Room.objects.filter(
            active=True
        ).select_related(
            'room_type'
        ).order_by('number'),
        label='Номер'
    )

    field_order = [
        'external_ref',
        'full_name',
        'email',
        'phone',
        'room',
        'arrival',
        'departure'
    ]

    def clean_phone(self):

        phone = self.cleaned_data['phone']

        if not phone:
            return phone

        digits = ''.join(
            char for char in phone if char.isdigit()
        )

        if (
            not 7 <= len(digits) <= 15
            or any(
                char not in '0123456789+()- '
                for char in phone
            )
        ):

            raise forms.ValidationError(
                'Введите корректный номер телефона.'
            )

        return phone