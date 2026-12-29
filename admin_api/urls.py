from django.urls import path
from inquiries.review_views import ReviewHideView

from .views import (
    AdminOrderListView,
    AnalyticsView,
    CropDetailView,
    CropListView,
    CropStatusView,
    DashboardView,
    InquiryDetailView,
    InquiryListView,
    AdminProfileView,
    SummaryReportView,
    SupportTicketDetailView,
    SupportTicketListView,
    UserDetailView,
    UserListView,
    UserStatusView,
)


urlpatterns = [
    path('reviews/<int:review_id>/hide/', ReviewHideView.as_view(), name='admin-review-hide'),
    path(
        "profile/",
        AdminProfileView.as_view(),
        name="admin-profile",
    ),

    path(
        "dashboard/",
        DashboardView.as_view(),
        name="admin-dashboard",
    ),

    path(
        "users/",
        UserListView.as_view(),
        name="admin-user-list",
    ),

    path(
        "users/<int:user_id>/",
        UserDetailView.as_view(),
        name="admin-user-detail",
    ),

    path(
        "users/<int:user_id>/status/",
        UserStatusView.as_view(),
        name="admin-user-status",
    ),

    path(
        "crops/",
        CropListView.as_view(),
        name="admin-crop-list",
    ),

    path(
        "crops/<int:crop_id>/",
        CropDetailView.as_view(),
        name="admin-crop-detail",
    ),

    path(
        "crops/<int:crop_id>/status/",
        CropStatusView.as_view(),
        name="admin-crop-status",
    ),

    path(
        "inquiries/",
        InquiryListView.as_view(),
        name="admin-inquiry-list",
    ),

    path(
        "inquiries/<int:inquiry_id>/",
        InquiryDetailView.as_view(),
        name="admin-inquiry-detail",
    ),

    path(
        "orders/",
        AdminOrderListView.as_view(),
        name="admin-order-list",
    ),

    # Customer Support APIs
    path(
        "support/",
        SupportTicketListView.as_view(),
        name="admin-support-list",
    ),

    path(
        "support/<int:ticket_id>/",
        SupportTicketDetailView.as_view(),
        name="admin-support-detail",
    ),

    path(
        "analytics/",
        AnalyticsView.as_view(),
        name="admin-analytics",
    ),

    path(
        "reports/summary/",
        SummaryReportView.as_view(),
        name="admin-summary-report",
    ),
]
