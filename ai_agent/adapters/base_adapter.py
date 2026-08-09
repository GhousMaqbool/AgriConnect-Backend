from __future__ import annotations

from abc import ABC, abstractmethod

from ai_agent.types.llm_response import LLMResponse
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_result import ToolResult


class BaseAdapter(ABC):
    """
    Base interface for all LLM providers.

    Every provider (Gemini, OpenAI, Claude, etc.)
    must implement this interface.
    """

    # ------------------------------------------------------------------
    # Provider Information
    # ------------------------------------------------------------------

    @property
    @abstractmethod
    def provider(self) -> str:
        """
        Provider name.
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
    # First Generation
    # ------------------------------------------------------------------

    @abstractmethod
    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict],
        tools: list[dict],
        context: ToolContext,
    ) -> LLMResponse:
        """
        Generate the initial LLM response.
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Continue Generation
    # ------------------------------------------------------------------

    @abstractmethod
    def continue_generation(
        self,
        *,
        response: LLMResponse,
        tool_result: ToolResult,
    ) -> LLMResponse:
        """
        Continue generation after a tool has executed.
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Final Response
    # ------------------------------------------------------------------

    @abstractmethod
    def build_final_response(
        self,
        response: LLMResponse,
    ) -> str:
        """
        Convert an LLMResponse into the final
        user-facing message.
        """
        raise NotImplementedError