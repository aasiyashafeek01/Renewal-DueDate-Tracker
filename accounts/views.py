from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.views import (
    LoginView,
    LogoutView,
    PasswordChangeView,
)
from django.urls import reverse, reverse_lazy

from .forms import IdentifierLoginForm


class CustomLoginView(LoginView):
    template_name = 'accounts/login.html'
    form_class = IdentifierLoginForm

    def get_success_url(self):
        if self.request.user.must_change_password:
            return reverse('accounts:password_change')

        return super().get_success_url()


class CustomPasswordChangeView(PasswordChangeView):
    template_name = 'accounts/password_change.html'
    success_url = reverse_lazy('accounts:login')

    def form_valid(self, form):
        response = super().form_valid(form)

        self.request.user.must_change_password = False
        self.request.user.save(update_fields=['must_change_password'])

        update_session_auth_hash(self.request, self.request.user)

        return response

class CustomLogoutView(LogoutView):
    next_page = reverse_lazy('accounts:login')