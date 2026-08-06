from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ai_agent.types.tool_call import ToolCall
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_result import ToolResult


class BaseAdapter(ABC):
    """
    Base interface for all Large Language Model (LLM) providers.

    Supported providers:
        - OpenAI
        - Gemini
        - Claude
        - Ollama
    """

    # ------------------------------------------------------------------
    # Provider Information
    # ------------------------------------------------------------------

    @property
    @abstractmethod
    def provider(self) -> str:
        """
        LLM provider name.
        """
        raise NotImplementedError

    @property
    @abstractmethod
    def model(self) -> str:
        """
        Active model name.
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Initial Chat
    # ------------------------------------------------------------------

    @abstractmethod
    def chat(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        context: ToolContext,
    ) -> dict[str, Any]:
        """
        Send the initial request to the LLM.

        Returns the raw provider response.
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Continue Conversation
    # ------------------------------------------------------------------

    @abstractmethod
    def continue_chat(
        self,
        *,
        previous_response_id: str,
        tool_result: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Continue an existing conversation after a tool
        has been executed.

        Returns the raw provider response.
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Tool Parsing
    # ------------------------------------------------------------------

    @abstractmethod
    def parse_tool_call(
        self,
        response: dict[str, Any],
    ) -> ToolCall | None:
        """
        Extract a tool call from the provider response.

        Returns:
            ToolCall

        or

            None
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Final Response
    # ------------------------------------------------------------------

    @abstractmethod
    def build_final_response(
        self,
        *,
        response: dict[str, Any],
        tool_result: ToolResult | None = None,
    ) -> str:
        """
        Convert the provider response into the final
        user-facing message.
        """
        raise NotImplementedError