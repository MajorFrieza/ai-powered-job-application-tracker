from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User


class RegistrationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('username', 'email')

    def clean_username(self):
        username = super().clean_username()
        # The demo account's name is reserved, so nobody can register it and take it over.
        if username.casefold() == settings.DEMO_USERNAME.casefold():
            raise forms.ValidationError('This username is reserved. Choose another.')
        return username

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Short labels and one hint. Every rule is still checked, and a broken one is explained
        # in an error message.
        self.fields['username'].help_text = ''
        self.fields['email'].label = 'Email (optional)'
        self.fields['password1'].help_text = 'At least 8 characters.'
        self.fields['password2'].label = 'Confirm password'
        self.fields['password2'].help_text = ''
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-control'


class LoginForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-control'
