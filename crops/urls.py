from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import CropViewSet
from .favourites import FavouriteCropDeleteView, FavouriteCropListCreateView

router = DefaultRouter()
router.register('', CropViewSet, basename='crops')

urlpatterns = [
    path('favourites/', FavouriteCropListCreateView.as_view(), name='crop-favourites'),
    path('favourites/<int:crop_id>/', FavouriteCropDeleteView.as_view(), name='crop-favourite-delete'),
    path('', include(router.urls)),
]
