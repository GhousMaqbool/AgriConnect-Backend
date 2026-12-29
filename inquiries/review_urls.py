from django.urls import path

from .review_views import FarmerReviewsView, ReviewEditView, ReviewReplyView


urlpatterns = [
    path('reviews/<int:review_id>/', ReviewEditView.as_view(), name='review-edit'),
    path('reviews/<int:review_id>/reply/', ReviewReplyView.as_view(), name='review-reply'),
    path('farmers/<int:farmer_id>/reviews/', FarmerReviewsView.as_view(), name='farmer-reviews'),
]
