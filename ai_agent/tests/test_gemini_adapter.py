from __future__ import annotations

from django.conf import settings
from django.test import TestCase

from ai_agent.adapters.gemini_adapter import GeminiAdapter
from ai_agent.types.tool_context import ToolContext


class GeminiAdapterSmokeTest(TestCase):
    """
    Smoke test for GeminiAdapter.

    Verifies that the adapter can communicate
    with Gemini and return an LLMResponse.
    """

    def setUp(self) -> None:

        self.adapter = GeminiAdapter(
            api_key=settings.GEMINI_API_KEY,
            model=settings.GEMINI_MODEL,
        )

    def test_simple_generation(self) -> None:

        response = self.adapter.generate(
            system_prompt="""
            You are a helpful AI assistant.
            Reply in one short sentence.
            """,
            messages=[
                {
                    "role": "user",
                    "content": "Say hello.",
                }
            ],
            tools=[],
            context=ToolContext(
                user=None,
            ),
        )

        self.assertIsNotNone(response)

        self.assertIsInstance(
            response.text,
            str,
        )

        self.assertGreater(
            len(response.text),
            0,
        )

        self.assertIsNone(
            response.tool_call,
        )

        print("\nGemini Response:")
        print(response.text)