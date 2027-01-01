import os
from datetime import timedelta
from pathlib import Path

import dj_database_url
from decouple import config


BASE_DIR = Path(__file__).resolve().parent.parent


# =========================================================
# SECURITY
# =========================================================

SECRET_KEY = config(
    "SECRET_KEY",
    default=os.environ.get("SECRET_KEY", "local-secret-key"),
)

DEBUG = config(
    "DEBUG",
    default=False,
    cast=bool,
)

ENABLE_MARKET_INTELLIGENCE = config(
    "ENABLE_MARKET_INTELLIGENCE",
    default=False,
    cast=bool,
)

ALLOWED_HOSTS = config(
    "ALLOWED_HOSTS",
    default="localhost,127.0.0.1,.onrender.com",
).split(",")

OPENWEATHER_API_KEY = config(
    "OPENWEATHER_API_KEY",
    default="",
)

GOOGLE_CLIENT_ID = config(
    "GOOGLE_CLIENT_ID",
    default=(
        "300944378866-bbj5h98f33pa8j42695elq7b5ttaknps."
        "apps.googleusercontent.com"
    ),
)

# Only this email may use the application admin role
# and admin APIs.
PRIMARY_ADMIN_EMAIL = config(
    "PRIMARY_ADMIN_EMAIL",
    default="",
).strip().lower()


# =========================================================
# APPLICATIONS
# =========================================================

INSTALLED_APPS = [
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt",

    # Local applications
    "accounts",
    "crops",
    "inquiries",
    "notifications_app",
    "chat",
    "weather",
    "admin_api",
    "ai_agent",

    # Django applications
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

if ENABLE_MARKET_INTELLIGENCE:
    INSTALLED_APPS.append("market_intelligence")


MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


ROOT_URLCONF = "core.urls"


# =========================================================
# TEMPLATES
# =========================================================

TEMPLATES = [
    {
        "BACKEND": (
            "django.template.backends.django."
            "DjangoTemplates"
        ),
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                (
                    "django.template.context_processors."
                    "request"
                ),
                (
                    "django.contrib.auth.context_processors."
                    "auth"
                ),
                (
                    "django.contrib.messages."
                    "context_processors.messages"
                ),
            ],
        },
    },
]


WSGI_APPLICATION = "core.wsgi.application"


# =========================================================
# DATABASE
# =========================================================

# Read DATABASE_URL from .env locally or from
# Render Environment Variables in production.
DATABASE_URL = config(
    "DATABASE_URL",
    default="",
).strip()


if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            ssl_require=True,
        )
    }
else:
    # Fallback for environments where DATABASE_URL
    # is not configured.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": config("DB_NAME"),
            "USER": config("DB_USER"),
            "PASSWORD": config("DB_PASSWORD"),
            "HOST": config("DB_HOST"),
            "PORT": config("DB_PORT"),
        }
    }


# =========================================================
# PASSWORD VALIDATION
# =========================================================

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "MinimumLengthValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "CommonPasswordValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "NumericPasswordValidator"
        ),
    },
]


# =========================================================
# INTERNATIONALIZATION
# =========================================================

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# =========================================================
# CLOUDINARY
# =========================================================

CLOUDINARY_STORAGE = {
    "CLOUD_NAME": config(
        "CLOUDINARY_CLOUD_NAME",
    ),
    "API_KEY": config(
        "CLOUDINARY_API_KEY",
    ),
    "API_SECRET": config(
        "CLOUDINARY_API_SECRET",
    ),
    "SECURE": True,
}


# =========================================================
# STATIC AND MEDIA STORAGE
# =========================================================

STATIC_URL = "/static/"

STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"


STORAGES = {
    "default": {
        "BACKEND": (
            "cloudinary_storage.storage."
            "MediaCloudinaryStorage"
        ),
    },
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage."
            "CompressedManifestStaticFilesStorage"
        ),
    },
}

# =========================================================
# GEMINI
# =========================================================

GEMINI_API_KEY = config(
    "GEMINI_API_KEY",
    default="",
)

GEMINI_MODEL = config(
    "GEMINI_MODEL",
    default="gemini-3.5-flash",
)


DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# =========================================================
# CORS
# =========================================================

CORS_ALLOW_ALL_ORIGINS = True


# =========================================================
# DJANGO REST FRAMEWORK
# =========================================================

# Set only after verifying the trusted proxy chain. Zero ignores forwarded
# headers; client-supplied X-Forwarded-For must never define a throttle identity.
AUTH_TRUSTED_PROXY_HOPS = config("AUTH_TRUSTED_PROXY_HOPS", default=0, cast=int)
# Login-only, shared database counters. Other APIs keep their existing policy.
AUTH_LOGIN_THROTTLE_RATES = {"account": (10, 900), "ip": (100, 900)}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        (
            "rest_framework_simplejwt.authentication."
            "JWTAuthentication"
        ),
    ),
}


# =========================================================
# JWT
# =========================================================

SIMPLE_JWT = {
    "USER_AUTHENTICATION_RULE": "accounts.session_views.session_user_allowed",
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=30),
    "ROTATE_REFRESH_TOKENS": False,
    "BLACKLIST_AFTER_ROTATION": False,
    "AUTH_HEADER_TYPES": ("Bearer",),
}


# =========================================================
# CACHE
# =========================================================

CACHES = {
    "default": {
        "BACKEND": (
            "django.core.cache.backends.locmem."
            "LocMemCache"
        ),
        "LOCATION": "agriconnect-weather-cache",
    }
}


# =========================================================
# BREVO EMAIL API
# =========================================================

# No email password or API key should ever be hardcoded here.

BREVO_API_KEY = config(
    "BREVO_API_KEY",
    default="",
)

DEFAULT_FROM_NAME = config(
    "DEFAULT_FROM_NAME",
    default="AgriConnect",
)

DEFAULT_FROM_EMAIL = config(
    "DEFAULT_FROM_EMAIL",
    default="",
)

EMAIL_TIMEOUT = config(
    "EMAIL_TIMEOUT",
    default=10,
    cast=int,
)

# Password-reset mail uses Django's email transport. Signup keeps its Brevo API.
EMAIL_HOST = config("EMAIL_HOST", default="").strip()
EMAIL_PORT = config("EMAIL_PORT", default=587, cast=int)
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=True, cast=bool)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST and DEFAULT_FROM_EMAIL
    else "accounts.email_backend.RedactedConsoleEmailBackend"
)


# =========================================================
# APPLICATIONS
# =========================================================

INSTALLED_APPS = [
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",

    # Local applications
    "accounts",
    "crops",
    "inquiries",
    "notifications_app",
    "chat",
    "weather",
    "admin_api",
    "ai_agent",
    "support",

    # Django applications
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

if ENABLE_MARKET_INTELLIGENCE:
    INSTALLED_APPS.append("market_intelligence")
