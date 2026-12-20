from django import forms
from django.contrib.auth.forms import (
    UserCreationForm,
    AuthenticationForm
)

from .models import User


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