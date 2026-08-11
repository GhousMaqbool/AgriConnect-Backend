from __future__ import annotations

import logging

from ai_agent.adapters.base_adapter import BaseAdapter
from ai_agent.executor import ToolExecutor
from ai_agent.registry import ToolRegistry
from ai_agent.repositories.conversation_repository import (
    ConversationRepository,
)
from ai_agent.types.ai_generation_result import AIGenerationResult
from ai_agent.types.llm_response import LLMResponse
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_result import ToolResult


logger = logging.getLogger(__name__)


class LLMService:
    """
    Coordinates communication between the LLM,
    Tool Registry, Tool Executor and Conversation Repository.
    """

    def __init__(
        self,
        *,
        adapter: BaseAdapter,
        registry: ToolRegistry,
        executor: ToolExecutor,
        conversation_repository: ConversationRepository,
    ) -> None:
        self._adapter = adapter
        self._registry = registry
        self._executor = executor
        self._conversation_repository = conversation_repository

    # ---------------------------------------------------------
    # Public API
    # ---------------------------------------------------------

    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict],
        context: ToolContext,
    ) -> AIGenerationResult:
        """
        Execute one complete AI request.

        Tool execution is handled automatically.
        """

        tools = self._registry.tools_for_context(
            context,
        )

        response = self._adapter.generate(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            context=context,
        )

        return self._handle_response(
            response=response,
            context=context,
        )

    # ---------------------------------------------------------
    # Internal Helpers
    # ---------------------------------------------------------

    def _handle_response(
        self,
        *,
        response: LLMResponse,
        context: ToolContext,
    ) -> AIGenerationResult:
        """
        Handle an LLM response and execute tools when required.
        """

        if response.tool_call is None:
            return AIGenerationResult(
                message=self._adapter.build_final_response(
                    response,
                ),
            )

        tool_result = self._execute_tool(
            response=response,
            context=context,
        )

        final_response = self._adapter.continue_generation(
            response=response,
            tool_result=tool_result,
        )

        action = tool_result.metadata.get("action")

        return AIGenerationResult(
            message=self._adapter.build_final_response(
                final_response,
            ),
            action=action,
        )

    def _execute_tool(
        self,
        *,
        response: LLMResponse,
        context: ToolContext,
    ) -> ToolResult:
        """
        Execute the requested tool.
        """

        tool_call = response.tool_call

        if tool_call is None:
            raise RuntimeError(
                "ToolCall is missing."
            )

        logger.info(
            "Executing tool '%s'.",
            tool_call.tool_slug,
        )

        return self._executor.execute(
            tool_slug=tool_call.tool_slug,
            arguments=tool_call.arguments,
            context=context,
        )