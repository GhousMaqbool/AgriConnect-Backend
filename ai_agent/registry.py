from __future__ import annotations

from collections import defaultdict

from ai_agent.tools.base import BaseTool
from ai_agent.types.tool_context import ToolContext


class ToolRegistry:
    """
    Stores and manages all AI tools.
    """

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}
        self._categories: dict[str, list[BaseTool]] = defaultdict(list)

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(
        self,
        tool: BaseTool,
    ) -> None:
        """
        Register a tool.
        """

        if tool.slug in self._tools:
            raise ValueError(
                f"Tool '{tool.slug}' is already registered."
            )

        self._tools[tool.slug] = tool
        self._categories[tool.category].append(tool)

    # ------------------------------------------------------------------
    # Getters
    # ------------------------------------------------------------------

    def get(
        self,
        slug: str,
    ) -> BaseTool:
        """
        Return a registered tool.
        """

        if slug not in self._tools:
            raise KeyError(
                f"Unknown tool '{slug}'."
            )

        return self._tools[slug]

    def all(self) -> list[BaseTool]:
        """
        Return all registered tools.
        """

        return list(self._tools.values())

    def by_category(
        self,
        category: str,
    ) -> list[BaseTool]:
        """
        Return tools belonging to a category.
        """

        return self._categories.get(
            category,
            [],
        )

    # ------------------------------------------------------------------
    # Context Filtering
    # ------------------------------------------------------------------

    def tools_for_context(
        self,
        context: ToolContext,
    ) -> list[BaseTool]:
        """
        Return only tools available
        for the current user and screen.
        """

        available: list[BaseTool] = []

        current_screen = context.current_screen

        for tool in self.all():

            metadata = tool.metadata

            if (
                metadata.screens
                and current_screen not in metadata.screens
            ):
                continue

            if not tool.can_execute(context):
                continue

            available.append(tool)

        return available