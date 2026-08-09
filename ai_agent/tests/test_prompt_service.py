from django.contrib.auth.models import User
from django.test import TestCase

from accounts.models import UserProfile
from ai_agent.services.prompt_service import PromptService
from ai_agent.types.tool_context import ToolContext


class PromptServiceTest(TestCase):

    def setUp(self):
        self.service = PromptService()

    def test_farmer_prompt(self):
        user = User.objects.create_user(
            username="farmer",
            password="test123",
        )

        UserProfile.objects.create(
            user=user,
            role="farmer",
        )

        context = ToolContext(
            user=user,
            current_screen="farmer_dashboard",
        )

        prompt = self.service.build_system_prompt(
            context=context,
        )

        self.assertIn(
            "AgriConnect",
            prompt,
        )

    def test_buyer_prompt(self):
        user = User.objects.create_user(
            username="buyer",
            password="test123",
        )

        UserProfile.objects.create(
            user=user,
            role="buyer",
        )

        context = ToolContext(
            user=user,
            current_screen="buyer_dashboard",
        )

        prompt = self.service.build_system_prompt(
            context=context,
        )

        self.assertIn(
            "AgriConnect",
            prompt,
        )