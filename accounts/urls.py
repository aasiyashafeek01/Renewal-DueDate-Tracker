
from django.urls import path

from .views import (
    CustomLoginView,
    CustomLogoutView,
    CustomPasswordChangeView,
    user_create,
    user_add_membership,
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
    path('users/create/', user_create, name='user_create'),
    path(
        'users/add-membership/',
        user_add_membership,
        name='user_add_membership',
    ),
]
