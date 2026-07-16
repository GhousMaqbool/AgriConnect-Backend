from django.contrib import admin
from django.urls import include, path

from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path('admin/', admin.site.urls),

    # Authentication APIs
    path('api/', include('accounts.urls')),

    # Crop APIs
    path('api/crops/', include('crops.urls')),

    # Inquiry APIs
    path('api/inquiries/', include('inquiries.urls')),

    # Notification APIs
    path('api/notifications/', include('notifications_app.urls')),

    # Chat APIs
    path('api/chats/', include('chat.urls')),
    # Weather APIs
    path("api/weather/", include("weather.urls")),
]

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )

    from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

urlpatterns = [
    # tumhare existing URLs
]

urlpatterns += static(
    settings.MEDIA_URL,
    document_root=settings.MEDIA_ROOT,
)