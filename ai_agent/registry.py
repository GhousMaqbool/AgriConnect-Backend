from __future__ import annotations

from collections import defaultdict

from ai_agent.tools.base import BaseTool
from ai_agent.types.tool_context import ToolContext


class ToolRegistry:

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}
        self._categories: dict[str, list[BaseTool]] = defaultdict(list)

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(self, tool: BaseTool) -> None:
        """
        Register a tool.
        """

        if tool.metadata.slug in self._tools:
            raise ValueError(
                f"Tool '{tool.name}' is already registered."
            )

        self._tools[tool.metadata.slug] = tool
        self._categories[tool.category].append(tool)

    # ------------------------------------------------------------------
    # Getters
    # ------------------------------------------------------------------

    def get(self, slug: str) -> BaseTool:
        """
        Get tool by name.
        """

        if slug not in self._tools:
            raise KeyError(f"Unknown tool '{slug}'.")

        return self._tools[slug]

    def all(self) -> list[BaseTool]:
        """
        Return all registered tools.
        """

        return list(self._tools.values())

    def by_category(self, category: str) -> list[BaseTool]:
        """
        Return all tools in a category.
        """

        return self._categories.get(category, [])

    # ------------------------------------------------------------------
    # Context Aware Tool Loading
    # ------------------------------------------------------------------

    def tools_for_context(
        self,
        context: ToolContext,
    ) -> list[BaseTool]:
        """
        Return only tools available for the current context.
        """

        available_tools: list[BaseTool] = []

        current_screen = context.current_screen

        for tool in self.all():

            metadata = tool.metadata

            # Screen Filter
            if (
                metadata.screens
                and current_screen not in metadata.screens
            ):
                continue

            # Permission Filter
            if not tool.can_execute(context):
                continue

            available_tools.append(tool)

        return available_tools

    # ------------------------------------------------------------------
    # OpenAI Schemas
    # ------------------------------------------------------------------

    def openai_schemas(
        self,
        tools: list[BaseTool] | None = None,
    ) -> list[dict]:
        """
        Convert tools into OpenAI Function Calling schemas.
        """

        selected_tools = tools or self.all()

        return [
            tool.to_openai_schema()
            for tool in selected_tools
        ]

    def schemas_for_context(
        self,
        context: ToolContext,
    ) -> list[dict]:
        """
        Return OpenAI schemas filtered by context.
        """

        return self.openai_schemas(
            self.tools_for_context(context)
        )