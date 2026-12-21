
from django.urls import path

from .views import (
    CustomLoginView,
    CustomLogoutView,
    CustomPasswordChangeView,
    org_user_list,
    user_add_membership,
    user_create,
    user_edit,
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
    path(
        'organizations/<int:organization_id>/users/',
        org_user_list,
        name='org_user_list',
    ),
    path(
        'organizations/<int:organization_id>/users/<int:membership_id>/edit/',
        user_edit,
        name='user_edit',
    ),
]
