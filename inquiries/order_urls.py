from django.urls import path
from .review_views import OrderReviewView

from .views import (
    OrderCancelView,
    OrderDetailView,
    OrderListView,
    OrderStatusView,
)


urlpatterns = [
    path('<int:order_id>/review/', OrderReviewView.as_view(), name='order-review'),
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
