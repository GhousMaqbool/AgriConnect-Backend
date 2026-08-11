from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase

from accounts.models import UserProfile
from ai_agent.adapters.gemini_adapter import GeminiAdapter
from ai_agent.executor import ToolExecutor
from ai_agent.registry import ToolRegistry
from ai_agent.repositories.conversation_repository import (
    ConversationRepository,
)
from ai_agent.services.llm_service import LLMService
from ai_agent.tools.crop.list_crop import ListCropTool
from ai_agent.types.ai_generation_result import AIGenerationResult
from ai_agent.types.tool_context import ToolContext


class LLMServiceSmokeTest(TestCase):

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
            ListCropTool(),
        )

        self.executor = ToolExecutor(
            registry=self.registry,
        )

        self.conversation_repository = (
            ConversationRepository()
        )

        self.adapter = GeminiAdapter(
            api_key=settings.GEMINI_API_KEY,
            model=settings.GEMINI_MODEL,
        )

        self.service = LLMService(
            adapter=self.adapter,
            registry=self.registry,
            executor=self.executor,
            conversation_repository=self.conversation_repository,
        )

    def test_chat(self) -> None:

        context = ToolContext(
            user=self.user,
            current_screen="my_crops",
        )

        # ---------------------------------------------------------
        # Verify tool is available for this context
        # ---------------------------------------------------------

        available_tools = self.registry.tools_for_context(
            context,
        )

        self.assertEqual(
            len(available_tools),
            1,
        )

        self.assertEqual(
            available_tools[0].slug,
            "crop.list",
        )

        # ---------------------------------------------------------
        # Send request to LLM
        # ---------------------------------------------------------

        response = self.service.generate(
            system_prompt="""
You are an AI assistant for AgriConnect.

If the user asks for information about their crops,
you MUST use the available crop tools.

Never invent crop data.
""".strip(),
            messages=[
                {
                    "role": "user",
                    "content": "Show my crops.",
                }
            ],
            context=context,
        )

        # ---------------------------------------------------------
        # Validate final response
        # ---------------------------------------------------------

        self.assertIsInstance(
            response,
            AIGenerationResult,
        )

        self.assertIsInstance(
            response.message,
            str,
        )

        self.assertGreater(
            len(response.message),
            0,
        )

        self.assertEqual(
            response.action,
            {
                "type": "navigate",
                "target": "my_crops",
            },
        )

        print("\nAssistant Response:\n")
        print(response.message)
        print("\nAssistant Action:\n")
        print(response.action)