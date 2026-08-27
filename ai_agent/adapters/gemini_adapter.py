from __future__ import annotations

import logging
from typing import Any

from google import genai
from google.genai import types

from ai_agent.adapters.base_adapter import BaseAdapter
from ai_agent.adapters.schema_builder import GeminiSchemaBuilder
from ai_agent.tools.base import BaseTool
from ai_agent.types.llm_response import LLMResponse
from ai_agent.types.tool_call import ToolCall
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_result import ToolResult

logger = logging.getLogger(__name__)


class GeminiAdapter(BaseAdapter):
    """
    Gemini implementation of BaseAdapter.
    """

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
    ) -> None:
        self._client = genai.Client(
            api_key=api_key,
        )
        self._model = model
        self._schema_builder = GeminiSchemaBuilder()

    # ==========================================================
    # Provider Information
    # ==========================================================

    @property
    def provider(self) -> str:
        return "gemini"

    @property
    def model(self) -> str:
        return self._model

    # ==========================================================
    # Private Helpers
    # ==========================================================

    def _build_contents(
        self,
        messages: list[dict],
    ) -> list[types.Content]:
        contents: list[types.Content] = []

        for message in messages:
            role = message["role"]

            if role == "system":
                continue
            if role == "developer":
                continue
            if role == "assistant":
                role = "model"

            contents.append(
                types.Content(
                    role=role,
                    parts=[
                        types.Part.from_text(
                            text=message["content"],
                        )
                    ],
                )
            )

        return contents

    def _build_tools(
        self,
        tools: list[BaseTool],
    ) -> list[types.Tool]:
        return self._schema_builder.build(
            tools,
        )

    def _extract_tool_call(self, response: Any) -> ToolCall | None:
        """
        Safely extract ToolCall from Gemini response across SDK versions.
        """
        # 1. Standard response.function_calls check
        function_calls = getattr(response, "function_calls", None)

        if function_calls:
            call = function_calls[0]

            logger.warning(
                "GEMINI TOOL CALL: name=%s args=%r",
                getattr(call, "name", None),
                getattr(call, "args", None),
            )

            return ToolCall(
                call_id=getattr(call, "id", ""),
                tool_slug=getattr(call, "name", ""),
                arguments=dict(getattr(call, "args", {})),
            )

        # 2. Fallback: Check candidate content parts directly
        try:
            candidates = getattr(response, "candidates", None)

            if candidates and len(candidates) > 0:
                parts = getattr(
                    candidates[0].content,
                    "parts",
                    [],
                ) or []

                for part in parts:
                    fn_call = getattr(
                        part,
                        "function_call",
                        None,
                    )

                    if fn_call:
                        logger.warning(
                            "GEMINI TOOL CALL FALLBACK: name=%s args=%r",
                            getattr(fn_call, "name", None),
                            getattr(fn_call, "args", None),
                        )

                        return ToolCall(
                            call_id=getattr(fn_call, "id", ""),
                            tool_slug=getattr(fn_call, "name", ""),
                            arguments=dict(
                                getattr(
                                    fn_call,
                                    "args",
                                    {},
                                )
                            ),
                        )

        except Exception as e:
            logger.warning(
                "Error inspecting response parts for function call: %s",
                e,
            )

        return None

    # ==========================================================
    # Generate
    # ==========================================================

    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict],
        tools: list[BaseTool],
        context: ToolContext,
    ) -> LLMResponse:
        contents = self._build_contents(
            messages,
        )

        gemini_tools = self._build_tools(
            tools,
        )

        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=gemini_tools,
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(
                    mode="ANY",
                ),
            ),
        )

        response = self._client.models.generate_content(
            model=self.model,
            contents=contents,
            config=config,
        )

        tool_call = self._extract_tool_call(response)

        text = ""
        try:
            text = response.text or ""
        except Exception as e:
            logger.warning("Failed to extract text from response: %s", e)

        finish_reason = None
        try:
            candidate = response.candidates[0]
            finish_reason = str(candidate.finish_reason)
        except Exception as e:
            logger.warning("Failed to extract finish_reason from response: %s", e)

        function_call_content = None
        if tool_call and getattr(response, "candidates", None):
            try:
                function_call_content = response.candidates[0].content
            except Exception as e:
                logger.warning("Failed to extract function_call_content: %s", e)

        return LLMResponse(
            text=text,
            tool_call=tool_call,
            finish_reason=finish_reason,
            raw_response=response,
            provider_context={
                "contents": contents,
                "function_call_content": function_call_content,
                "tools": tools,
            },
        )

    # ==========================================================
    # Continue Generation
    # ==========================================================

    def continue_generation(
        self,
        *,
        response: LLMResponse,
        tool_result: ToolResult,
    ) -> LLMResponse:
        """
        Continue generation after a tool has been executed.
        """
        logger.warning(
            "GEMINI CONTINUE START: tool=%s success=%s",
            response.tool_call.tool_slug if response.tool_call else None,
            tool_result.success,
        )
        logger.warning(
            "GEMINI CONTINUE CONTENTS COUNT: %s",
            len(
                (response.provider_context or {}).get(
                    "contents",
                    [],
                )
            ),
        )

        context = response.provider_context or {}

        contents = list(
            context.get(
                "contents",
                [],
            )
        )

        function_call = context.get(
            "function_call_content",
        )

        tools = context.get(
            "tools",
            [],
        )

        tool_call = response.tool_call

        if function_call is None or tool_call is None:
            logger.error(
                "Cannot continue generation: missing function call content or ToolCall in context."
            )
            return LLMResponse(
                text="An internal error occurred while processing tool results.",
                tool_call=None,
                finish_reason="ERROR",
                raw_response=response.raw_response,
                provider_context=context,
            )

        # ---------------------------------------------------------
        # Avoid mutating the original contents list
        # ---------------------------------------------------------
        updated_contents = contents.copy()
        updated_contents.append(function_call)

        # ---------------------------------------------------------
        # Build function response
        # ---------------------------------------------------------
        function_response = types.Part.from_function_response(
            name=tool_call.tool_slug,
            response={
                "success": tool_result.success,
                "message": tool_result.message,
                "data": tool_result.data,
                "errors": tool_result.errors,
            },
        )

        updated_contents.append(
            types.Content(
                role="user",
                parts=[
                    function_response,
                ],
            )
        )

        # ---------------------------------------------------------
        # Build tools config for continuation
        # ---------------------------------------------------------
        gemini_tools = self._build_tools(tools)

        config = types.GenerateContentConfig(
            tools=gemini_tools,
        )

        # ---------------------------------------------------------
        # Continue generation
        # ---------------------------------------------------------
        logger.warning(
            "GEMINI CONTINUE: calling generate_content()"
        )
        final_response = self._client.models.generate_content(
            model=self.model,
            contents=updated_contents,
            config=config,
        )
        logger.warning(
            "GEMINI CONTINUE: generate_content() returned"
        )

        text = ""
        try:
            text = final_response.text or ""
        except Exception as e:
            logger.warning("Failed to extract text from final response: %s", e)

        finish_reason = None
        try:
            finish_reason = str(final_response.candidates[0].finish_reason)
        except Exception as e:
            logger.warning("Failed to extract finish_reason from final response: %s", e)

        new_tool_call = self._extract_tool_call(final_response)

        new_function_call_content = None
        if new_tool_call and getattr(final_response, "candidates", None):
            try:
                new_function_call_content = final_response.candidates[0].content
            except Exception as e:
                logger.warning("Failed to extract new function_call_content: %s", e)

        return LLMResponse(
            text=text,
            tool_call=new_tool_call,
            finish_reason=finish_reason,
            raw_response=final_response,
            provider_context={
                "contents": updated_contents,
                "function_call_content": new_function_call_content,
                "tools": tools,
            },
        )

    def build_final_response(
        self,
        response: LLMResponse,
    ) -> str:
        """
        Convert an LLMResponse into the final
        user-facing message.
        """
        return response.text or ""