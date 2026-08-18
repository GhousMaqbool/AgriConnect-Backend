from django.urls import path

from .views import (
    SupportTicketDetailView,
    SupportTicketListCreateView,
)


urlpatterns = [
    path(
        "tickets/",
        SupportTicketListCreateView.as_view(),
        name="support-ticket-list-create",
    ),
    path(
        "tickets/<int:pk>/",
        SupportTicketDetailView.as_view(),
        name="support-ticket-detail",
    ),
]