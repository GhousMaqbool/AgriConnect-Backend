from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from inquiries.views import FarmerDashboardStatsView
from inquiries.sales_summary import FarmerSalesSummaryView


urlpatterns = [
    path("admin/", admin.site.urls),

    # Authentication APIs
    path("api/", include("accounts.urls")),

    # Crop APIs
    path("api/crops/", include("crops.urls")),
    path("api/farmer/sales-summary/", FarmerSalesSummaryView.as_view(), name="farmer-sales-summary"),

    path(
        "api/farmer/dashboard-stats/",
        FarmerDashboardStatsView.as_view(),
    ),

    # Inquiry APIs
    path("api/inquiries/", include("inquiries.urls")),

    # Order APIs
    path("api/orders/", include("inquiries.order_urls")),
    path("api/", include("inquiries.review_urls")),

    # Notification APIs
    path(
        "api/notifications/",
        include("notifications_app.urls"),
    ),

    # Chat APIs
    path(
        "api/chat/",
        include("chat.urls"),
    ),

    # Weather APIs
    path(
        "api/weather/",
        include("weather.urls"),
    ),

    # AI APIs
    path(
        "api/ai/",
        include("ai_agent.urls"),
    ),

    # Admin APIs
    path(
        "api/admin/",
        include("admin_api.urls"),
    ),

    # Customer Support APIs
    path(
        "api/support/",
        include("support.urls"),
    ),
]


if settings.ENABLE_MARKET_INTELLIGENCE:
    urlpatterns.append(
        path(
            "api/market/",
            include("market_intelligence.urls"),
        )
    )


urlpatterns += static(
    settings.MEDIA_URL,
    document_root=settings.MEDIA_ROOT,
)
