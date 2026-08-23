from __future__ import annotations

from django.contrib.auth.models import User
from django.test import TestCase

from accounts.models import UserProfile
from ai_agent.executor import ToolExecutor
from ai_agent.registry import ToolRegistry
from ai_agent.repositories.conversation_repository import (
    ConversationRepository,
)
from ai_agent.services.llm_service import LLMService
from ai_agent.tools.crop.create_crop import CreateCropTool
from ai_agent.types.llm_response import LLMResponse
from ai_agent.types.tool_call import ToolCall
from ai_agent.types.tool_context import ToolContext
from crops.models import Crop


class CropConfirmationTest(TestCase):

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="farmer",
            password="test123",
        )

        UserProfile.objects.create(
            user=self.user,
            role="farmer",
        )

        self.registry = ToolRegistry()

        self.registry.register(
            CreateCropTool(),
        )

        self.executor = ToolExecutor(
            registry=self.registry,
        )

        self.repository = ConversationRepository()

        self.conversation = (
            self.repository.get_or_create(
                conversation_id=None,
                user=self.user,
            )
        )

        self.context = ToolContext(
            user=self.user,
            conversation_id=str(
                self.conversation.id,
            ),
            current_screen="add_crop",
        )

        self.service = LLMService(
            adapter=None,
            registry=self.registry,
            executor=self.executor,
            conversation_repository=self.repository,
        )

    # ---------------------------------------------------------
    # Direct Executor Tests
    # ---------------------------------------------------------

    def test_confirmation_required(self) -> None:
        """
        Verify that crop creation requires confirmation
        and does not create a database record immediately.
        """

        result = self.executor.execute(
            tool_slug="crop.create",
            arguments={
                "name": "Wheat",
                "category": "grains",
                "quantity": 500,
                "unit": "kg",
                "price_per_unit": 100,
                "farm_location": "Lahore",
            },
            context=self.context,
        )

        self.assertFalse(
            result.success,
        )

        self.assertTrue(
            result.metadata.get(
                "confirmation_required",
                False,
            ),
        )

        self.assertEqual(
            result.metadata["tool_slug"],
            "crop.create",
        )

        self.assertEqual(
            result.metadata["arguments"]["name"],
            "Wheat",
        )

        self.assertEqual(
            Crop.objects.count(),
            0,
        )

    def test_confirmed_crop_creation(self) -> None:
        """
        Verify that a confirmed crop creation is executed.
        """

        result = self.executor.execute(
            tool_slug="crop.create",
            arguments={
                "name": "Wheat",
                "category": "grains",
                "quantity": 500,
                "unit": "kg",
                "price_per_unit": 100,
                "farm_location": "Lahore",
            },
            context=self.context,
            confirmed=True,
        )

        self.assertTrue(
            result.success,
        )

        self.assertEqual(
            Crop.objects.count(),
            1,
        )

        crop = Crop.objects.first()

        self.assertIsNotNone(
            crop,
        )

        self.assertEqual(
            crop.name,
            "Wheat",
        )

        self.assertEqual(
            crop.farmer,
            self.user,
        )

    def test_crop_create_replaces_stale_confirmation(self) -> None:
        """
        A crop-create request must return a fresh confirmation instead
        of falling through when a prior confirmation is still pending.
        """

        self.repository.save_pending_confirmation(
            conversation=self.conversation,
            tool_slug="crop.create",
            arguments={
                "name": "Wheat",
                "category": "grains",
                "quantity": 100,
                "unit": "kg",
                "price_per_unit": 50,
                "farm_location": "Lahore",
            },
        )

        result = self.service._handle_crop_create(
            response=LLMResponse(
                tool_call=ToolCall(
                    call_id="call-1",
                    tool_slug="crop.create",
                    arguments={
                        "name": "Mangoes",
                        "category": "fruits",
                        "quantity": 500,
                        "unit": "kg",
                        "price_per_unit": 300,
                        "farm_location": "Sahiwal",
                    },
                ),
            ),
            context=self.context,
        )

        self.assertNotEqual(
            result.message,
            "I could not prepare the crop listing for confirmation.",
        )

        self.assertIn(
            "Should I create this listing?",
            result.message,
        )

        self.assertEqual(
            result.action,
            {
                "type": "navigate",
                "target": "add_crop",
            },
        )

    # ---------------------------------------------------------
    # Conversation Confirmation
    # ---------------------------------------------------------

    def test_pending_confirmation_persistence(self) -> None:
        """
        Verify that a pending confirmation is persisted
        in the conversation.
        """

        arguments = {
            "name": "Wheat",
            "category": "grains",
            "quantity": 500,
            "unit": "kg",
            "price_per_unit": 100,
            "farm_location": "Lahore",
        }

        self.repository.save_pending_confirmation(
            conversation=self.conversation,
            tool_slug="crop.create",
            arguments=arguments,
        )

        pending = (
            self.repository.get_pending_confirmation(
                conversation=self.conversation,
            )
        )

        self.assertIsNotNone(
            pending,
        )

        self.assertEqual(
            pending.tool_slug,
            "crop.create",
        )

        self.assertEqual(
            pending.payload["tool_slug"],
            "crop.create",
        )

        self.assertEqual(
            pending.payload["arguments"]["name"],
            "Wheat",
        )

    def test_yes_executes_pending_crop_creation(self) -> None:
        """
        Verify that replying Yes executes the pending
        crop creation and clears the confirmation.
        """

        arguments = {
            "name": "Wheat",
            "category": "grains",
            "quantity": 500,
            "unit": "kg",
            "price_per_unit": 100,
            "farm_location": "Lahore",
        }

        self.repository.save_pending_confirmation(
            conversation=self.conversation,
            tool_slug="crop.create",
            arguments=arguments,
        )

        pending = (
            self.repository.get_pending_confirmation(
                conversation=self.conversation,
            )
        )

        self.assertIsNotNone(
            pending,
        )

        result = self.executor.execute(
            tool_slug=pending.payload["tool_slug"],
            arguments=pending.payload["arguments"],
            context=self.context,
            confirmed=True,
        )

        self.assertTrue(
            result.success,
        )

        self.assertEqual(
            Crop.objects.count(),
            1,
        )

        crop = Crop.objects.first()

        self.assertIsNotNone(
            crop,
        )

        self.assertEqual(
            crop.name,
            "Wheat",
        )

        self.assertEqual(
            crop.quantity,
            500,
        )

        self.assertEqual(
            crop.price_per_unit,
            100,
        )

        self.repository.clear_pending_confirmation(
            conversation=self.conversation,
        )

        remaining = (
            self.repository.get_pending_confirmation(
                conversation=self.conversation,
            )
        )

        self.assertIsNone(
            remaining,
        )

    def test_no_cancels_pending_confirmation(self) -> None:
        """
        Verify that a pending confirmation can be cancelled.
        """

        self.repository.save_pending_confirmation(
            conversation=self.conversation,
            tool_slug="crop.create",
            arguments={
                "name": "Wheat",
                "category": "grains",
                "quantity": 500,
                "unit": "kg",
                "price_per_unit": 100,
                "farm_location": "Lahore",
            },
        )

        self.repository.clear_pending_confirmation(
            conversation=self.conversation,
        )

        self.assertEqual(
            Crop.objects.count(),
            0,
        )

        pending = (
            self.repository.get_pending_confirmation(
                conversation=self.conversation,
            )
        )

        self.assertIsNone(
            pending,
        )
