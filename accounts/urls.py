from django.urls import path

from .views import (
    CustomLoginView,
    CustomLogoutView,
    CustomPasswordChangeView,
)

app_name = 'accounts'

urlpatterns = [
    path('login/', CustomLoginView.as_view(), name='login'),
    path(
        'password-change/',
        CustomPasswordChangeView.as_view(),
        name='password_change',
    ),
    path('logout/', CustomLogoutView.as_view(), name='logout'),
]