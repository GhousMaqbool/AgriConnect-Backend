from django.urls import path
from django.urls import include, path   

from .views import (
    RegisterView,
    LoginView,
    GoogleLoginView,
    ForgotPasswordView,
    VerifyResetOTPView,
    VerifyEmailOTPView,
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
        'google-login/',
        GoogleLoginView.as_view(),
        name='google-login'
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
        'verify-email-otp/',
        VerifyEmailOTPView.as_view(),
        name='verify-email-otp'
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
