from django.urls import path
from django.urls import include, path   
from rest_framework_simplejwt.views import TokenBlacklistView

from .session_views import SessionRefreshView, SessionView
from .password_change import PasswordChangeView

from .views import (
    RegisterView,
    LoginView,
    GoogleLoginView,
    ForgotPasswordView,
    VerifyResetOTPView,
    VerifyEmailOTPView,
    ResendEmailOTPView,
    ResetPasswordView,
    ProfileView,
)

urlpatterns = [
    path("change-password/", PasswordChangeView.as_view(), name="change-password"),
    path("token/refresh/", SessionRefreshView.as_view(), name="token-refresh"),
    path("logout/", TokenBlacklistView.as_view(), name="session-logout"),
    path("session/", SessionView.as_view(), name="current-session"),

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
        'resend-email-otp/',
        ResendEmailOTPView.as_view(),
        name='resend-email-otp'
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
