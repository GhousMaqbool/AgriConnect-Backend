from __future__ import annotations

from google.genai import types

from ai_agent.tools.base import BaseTool


class GeminiSchemaBuilder:
    """
    Builds Gemini Function Declarations from registered AI tools.
    """

    def build(
        self,
        tools: list[BaseTool],
    ) -> list[types.Tool]:
        """
        Convert all tools into Gemini Tool definitions.
        """

        declarations = [
            self._build_function(tool)
            for tool in tools
            if tool.enabled
        ]

        return [
            types.Tool(
                function_declarations=declarations,
            )
        ]

    # ------------------------------------------------------------------
    # Private Helpers
    # ------------------------------------------------------------------

    def _build_function(
        self,
        tool: BaseTool,
    ) -> types.FunctionDeclaration:
        """
        Convert one BaseTool into a Gemini FunctionDeclaration.
        """

        return types.FunctionDeclaration(
            name=tool.slug,
            description=tool.description,
            parameters=tool.parameters_schema,
        )   