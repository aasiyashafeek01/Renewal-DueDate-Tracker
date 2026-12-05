
from django import forms
from django.contrib.auth.forms import AuthenticationForm


class IdentifierLoginForm(AuthenticationForm):

    username = forms.CharField(
        label="Email / User ID / Mobile Number",
        max_length=254,
        widget=forms.TextInput(
            attrs={
                "autofocus": True,
                "autocomplete": "username",
                "placeholder": "Enter your email, user ID or mobile number",
            }
        ),
    )

    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "current-password",
                "placeholder": "Enter your password",
            }
        ),
    )
