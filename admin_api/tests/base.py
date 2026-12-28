from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import UserProfile
from crops.models import Crop
from inquiries.models import Inquiry


@override_settings(PRIMARY_ADMIN_EMAIL="admin@example.com")
class AdminAPITestCase(APITestCase):
    def make_user(self, username, role="farmer", is_staff=False, is_superuser=False, verified=True, active=True):
        user = User.objects.create_user(
            username=username,
            email=f"{username}@example.com",
            password="test-password",
            is_staff=is_staff,
            is_superuser=is_superuser,
            is_active=active,
        )
        UserProfile.objects.create(user=user, role=role, is_email_verified=verified)
        return user

    def authenticate(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")

    def make_crop(self, farmer, name="Wheat", status="active", category="grains"):
        return Crop.objects.create(
            farmer=farmer, name=name, category=category, quantity="10.00", unit="kg",
            price_per_unit="100.00", farm_location="Sahiwal", status=status,
        )

    def make_inquiry(self, crop, buyer, status="pending"):
        return Inquiry.objects.create(
            crop=crop, buyer=buyer, farmer=crop.farmer, message="Interested",
            offered_price="90.00", quantity_requested="5.00", status=status,
        )

