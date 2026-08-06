from __future__ import annotations

import json
from typing import Any

from openai import OpenAI

from ai_agent.adapters.base_adapter import BaseAdapter
from ai_agent.types.tool_call import ToolCall
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_result import ToolResult


class OpenAIAdapter(BaseAdapter):
    """
    OpenAI implementation of the BaseAdapter.
    """

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
    ) -> None:
        self._client = OpenAI(api_key=api_key)
        self._model = model

    # ------------------------------------------------------------------
    # Provider Information
    # ------------------------------------------------------------------

    @property
    def provider(self) -> str:
        return "openai"

    @property
    def model(self) -> str:
        return self._model

    # ------------------------------------------------------------------
    # Initial Chat
    # ------------------------------------------------------------------

    def chat(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        context: ToolContext,
    ) -> dict[str, Any]:
        """
        Send the initial request to OpenAI.
        """

        response = self._client.responses.create(
            model=self.model,
            instructions=system_prompt,
            input=messages,
            tools=tools,
        )

        return response.model_dump()

    # ------------------------------------------------------------------
    # Continue Conversation
    # ------------------------------------------------------------------

    def continue_chat(
        self,
        *,
        previous_response_id: str,
        tool_result: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Continue the conversation after a tool has been executed.
        """

        response = self._client.responses.create(
            previous_response_id=previous_response_id,
            input=[
                {
                    "type": "function_call_output",
                    "call_id": tool_result["call_id"],
                    "output": tool_result["output"],
                }
            ],
        )

        return response.model_dump()

    # ------------------------------------------------------------------
    # Tool Parsing
    # ------------------------------------------------------------------

    def parse_tool_call(
        self,
        response: dict[str, Any],
    ) -> ToolCall | None:
        """
        Extract tool call information from the provider response.
        """

        outputs = response.get("output", [])

        for item in outputs:

            if item.get("type") != "function_call":
                continue

            arguments = item.get("arguments", "{}")

            return ToolCall(
                call_id=item["call_id"],
                tool_slug=item["name"],
                arguments=json.loads(arguments),
            )

        return None

    # ------------------------------------------------------------------
    # Final User Response
    # ------------------------------------------------------------------

    def build_final_response(
        self,
        *,
        response: dict[str, Any],
        tool_result: ToolResult | None = None,
    ) -> str:
        """
        Build the final user-facing response.
        """

        outputs = response.get("output", [])

        for item in outputs:

            if item.get("type") != "message":
                continue

            for content in item.get("content", []):

                if content.get("type") == "output_text":
                    return content["text"]

        return ""