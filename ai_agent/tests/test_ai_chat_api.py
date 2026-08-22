from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import UserProfile
from ai_agent.models import Conversation, ConversationMessage
from ai_agent.repositories.conversation_repository import (
    ConversationRepository,
)
from ai_agent.types.ai_generation_result import AIGenerationResult


class AIChatAPITest(TestCase):
    """
    Tests for the AI chat API endpoint.
    """

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="farmer",
            password="test123",
        )

        UserProfile.objects.create(
            user=self.user,
            role="farmer",
        )

        self.client = APIClient()

        self.client.force_authenticate(
            user=self.user,
        )

        self.url = "/api/ai/chat/"

    # ---------------------------------------------------------
    # New Conversation
    # ---------------------------------------------------------

    @patch(
        "ai_agent.views.AIContainer",
    )
    def test_create_new_conversation(
        self,
        mock_container,
    ) -> None:
        mock_container.return_value.conversation_repository = (
            ConversationRepository()
        )

        mock_container.return_value.llm_service.generate.return_value = (
            AIGenerationResult(
                message="You don't have any crops listed at the moment.",
                action={
                    "type": "navigate",
                    "target": "my_crops",
                },
            )
        )

        response = self.client.post(
            self.url,
            {
                "message": "Show my crops.",
                "current_screen": "my_crops",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        body = response.json()

        self.assertTrue(
            body["success"],
        )

        self.assertEqual(
            body["message"],
            "You don't have any crops listed at the moment.",
        )

        self.assertEqual(
            body["action"],
            {
                "type": "navigate",
                "target": "my_crops",
            },
        )

        self.assertIsNotNone(
            body["conversation_id"],
        )

        conversation = Conversation.objects.get(
            id=body["conversation_id"],
        )

        self.assertEqual(
            conversation.user,
            self.user,
        )

        messages = ConversationMessage.objects.filter(
            conversation=conversation,
        ).order_by("created_at")

        self.assertEqual(
            messages.count(),
            2,
        )

        self.assertEqual(
            messages[0].role,
            "user",
        )

        self.assertEqual(
            messages[0].content,
            "Show my crops.",
        )

        self.assertEqual(
            messages[1].role,
            "assistant",
        )

        self.assertEqual(
            messages[1].content,
            "You don't have any crops listed at the moment.",
        )

    # ---------------------------------------------------------
    # Existing Conversation
    # ---------------------------------------------------------

    @patch(
        "ai_agent.views.AIContainer",
    )
    def test_existing_conversation(
        self,
        mock_container,
    ) -> None:
        mock_container.return_value.conversation_repository = (
            ConversationRepository()
        )

        mock_container.return_value.llm_service.generate.return_value = (
            AIGenerationResult(
                message="Here are your crops.",
                action=None,
            )
        )

        conversation = Conversation.objects.create(
            user=self.user,
            title="My Crops",
        )

        ConversationMessage.objects.create(
            conversation=conversation,
            role="user",
            content="Hello",
        )

        ConversationMessage.objects.create(
            conversation=conversation,
            role="assistant",
            content="Hello! How can I help you?",
        )

        response = self.client.post(
            self.url,
            {
                "message": "Show my crops.",
                "conversation_id": str(
                    conversation.id,
                ),
                "current_screen": "my_crops",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        body = response.json()

        self.assertTrue(
            body["success"],
        )

        self.assertEqual(
            body["conversation_id"],
            str(conversation.id),
        )

        self.assertIsNone(
            body["action"],
        )

        messages = ConversationMessage.objects.filter(
            conversation=conversation,
        ).order_by("created_at")

        self.assertEqual(
            messages.count(),
            4,
        )

        self.assertEqual(
            messages[2].role,
            "user",
        )

        self.assertEqual(
            messages[2].content,
            "Show my crops.",
        )

        self.assertEqual(
            messages[3].role,
            "assistant",
        )

        self.assertEqual(
            messages[3].content,
            "Here are your crops.",
        )

        # ---------------------------------------------------------
        # LLM Call Assertions
        # ---------------------------------------------------------
        generate_mock = (
            mock_container.return_value
            .llm_service
            .generate
        )

        generate_mock.assert_called_once()

        call_kwargs = generate_mock.call_args.kwargs

        passed_messages = call_kwargs["messages"]

        self.assertEqual(
            passed_messages[1]["role"],
            "user",
        )

        self.assertEqual(
            passed_messages[1]["content"],
            "Hello",
        )

        self.assertEqual(
            passed_messages[2]["role"],
            "assistant",
        )

        self.assertEqual(
            passed_messages[2]["content"],
            "Hello! How can I help you?",
        )

        self.assertEqual(
            passed_messages[3]["role"],
            "user",
        )

        self.assertEqual(
            passed_messages[3]["content"],
            "Show my crops.",
        )

    # ---------------------------------------------------------
    # Authentication
    # ---------------------------------------------------------

    def test_requires_authentication(self) -> None:
        self.client.force_authenticate(
            user=None,
        )

        response = self.client.post(
            self.url,
            {
                "message": "Show my crops.",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            401,
        )

    # ---------------------------------------------------------
    # Validation
    # ---------------------------------------------------------

    def test_message_is_required(self) -> None:
        response = self.client.post(
            self.url,
            {
                "current_screen": "my_crops",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            400,
        )

        body = response.json()

        self.assertFalse(
            body["success"],
        )

    def test_invalid_conversation_id(self) -> None:
        response = self.client.post(
            self.url,
            {
                "message": "Show my crops.",
                "conversation_id": 123,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            400,
        )

        body = response.json()

        self.assertFalse(
            body["success"],
        )