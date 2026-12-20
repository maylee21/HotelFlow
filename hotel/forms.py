from django import forms
from django.contrib.auth.forms import (
    UserCreationForm,
    AuthenticationForm
)

from .models import User, RoomType, Room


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