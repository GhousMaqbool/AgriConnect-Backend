from __future__ import annotations

from typing import Any

from ai_agent.adapters.base_adapter import BaseAdapter
from ai_agent.executor import ToolExecutor
from ai_agent.registry import ToolRegistry
from ai_agent.types.tool_context import ToolContext


class LLMService:
    """
    Coordinates communication between the LLM,
    Tool Registry and Tool Executor.
    """

    def __init__(
        self,
        *,
        adapter: BaseAdapter,
        registry: ToolRegistry,
        executor: ToolExecutor,
    ) -> None:
        self.adapter = adapter
        self.registry = registry
        self.executor = executor

    def chat(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        context: ToolContext,
    ) -> str:
        """
        Main AI execution flow.
        """

        # ----------------------------------------------------------
        # Load relevant tools
        # ----------------------------------------------------------

        tool_schemas = self.registry.schemas_for_context(context)

        # ----------------------------------------------------------
        # First LLM Request
        # ----------------------------------------------------------

        response = self.adapter.chat(
            system_prompt=system_prompt,
            messages=messages,
            tools=tool_schemas,
            context=context,
        )

        # ----------------------------------------------------------
        # Check if model requested a tool
        # ----------------------------------------------------------

        tool_call = self.adapter.parse_tool_call(response)

        if tool_call is None:
            return self.adapter.build_final_response(
                response=response,
            )

        # ----------------------------------------------------------
        # Execute Tool
        # ----------------------------------------------------------

        tool_result = self.executor.execute(
            tool_slug=tool_call.tool_slug,
            arguments=tool_call.arguments,
            context=context,
        )

        # ----------------------------------------------------------
        # Continue Conversation
        # ----------------------------------------------------------

        final_response = self.adapter.continue_chat(
            previous_response_id=response["id"],
            tool_result={
                "call_id": tool_call.call_id,
                "output": {
                    "success": tool_result.success,
                    "message": tool_result.message,
                    "data": tool_result.data,
                    "errors": tool_result.errors,
                    "metadata": tool_result.metadata,
                },
            },
        )

        # ----------------------------------------------------------
        # Return Final Response
        # ----------------------------------------------------------

        return self.adapter.build_final_response(
            response=final_response,
            tool_result=tool_result,
        )