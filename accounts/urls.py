from django.urls import path

from .views import (
    RegisterView,
    LoginView,
    ForgotPasswordView,
    VerifyResetOTPView,
    ResetPasswordView,
    ProfileView,
)

urlpatterns = [
    path(
        'register/',
        RegisterView.as_view(),
        name='register'
    ),

    path(
        'login/',
        LoginView.as_view(),
        name='login'
    ),

    path(
        'forgot-password/',
        ForgotPasswordView.as_view(),
        name='forgot-password'
    ),

    path(
        'verify-reset-otp/',
        VerifyResetOTPView.as_view(),
        name='verify-reset-otp'
    ),

    path(
        'reset-password/',
        ResetPasswordView.as_view(),
        name='reset-password'
    ),

    path(
        'profile/',
        ProfileView.as_view(),
        name='profile'
    ),
]
