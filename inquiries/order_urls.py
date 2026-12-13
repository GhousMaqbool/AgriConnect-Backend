from django.urls import path

from .views import (
    OrderCancelView,
    OrderDetailView,
    OrderListView,
    OrderStatusView,
)


urlpatterns = [
    path('', OrderListView.as_view(), name='order-list'),
    path('<int:order_id>/', OrderDetailView.as_view(), name='order-detail'),
    path(
        '<int:order_id>/status/',
        OrderStatusView.as_view(),
        name='order-status',
    ),
    path(
        '<int:order_id>/cancel/',
        OrderCancelView.as_view(),
        name='order-cancel',
    ),
]
