from __future__ import annotations

import logging

from ai_agent.registry import ToolRegistry
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_result import ToolResult


logger = logging.getLogger(__name__)


class ToolExecutor:
    """
    Executes registered AI tools safely.

    Responsibilities:
    - Resolve tool by slug
    - Check permissions
    - Validate arguments
    - Handle confirmation requirements
    - Execute the tool
    - Convert unexpected exceptions into ToolResult
    """

    def __init__(
        self,
        *,
        registry: ToolRegistry,
    ) -> None:
        self.registry = registry

    def execute(
        self,
        *,
        tool_slug: str,
        arguments: dict,
        context: ToolContext,
        confirmed: bool = False,
    ) -> ToolResult:
        """
        Execute a registered AI tool.

        A tool requiring confirmation can only execute when
        confirmed=True.
        """

        # ---------------------------------------------------------
        # Resolve tool
        # ---------------------------------------------------------

        try:
            tool = self.registry.get(
                tool_slug,
            )
        except KeyError:
            return ToolResult(
                success=False,
                message=f"Unknown tool: {tool_slug}.",
                errors=[
                    f"Tool '{tool_slug}' is not registered.",
                ],
            )

        # ---------------------------------------------------------
        # Check enabled state
        # ---------------------------------------------------------

        if not tool.enabled:
            return ToolResult(
                success=False,
                message="This tool is currently unavailable.",
                errors=[
                    f"Tool '{tool_slug}' is disabled.",
                ],
            )

        # ---------------------------------------------------------
        # Check permissions
        # ---------------------------------------------------------

        if not tool.can_execute(context):
            return ToolResult(
                success=False,
                message="You are not allowed to use this tool.",
                errors=[
                    f"User is not allowed to execute '{tool_slug}'.",
                ],
            )

        # ---------------------------------------------------------
        # Validate arguments
        # ---------------------------------------------------------

        if not isinstance(arguments, dict):
            return ToolResult(
                success=False,
                message="Invalid tool arguments.",
                errors=[
                    "Tool arguments must be an object.",
                ],
            )

        try:
            tool.validate(
                arguments,
            )

        except Exception as exc:
            logger.warning(
                "Tool validation failed for '%s': %s",
                tool_slug,
                exc,
            )

            return ToolResult(
                success=False,
                message="Invalid tool arguments.",
                errors=[
                    str(exc),
                ],
            )

        # ---------------------------------------------------------
        # Confirmation
        # ---------------------------------------------------------

        if tool.requires_confirmation and not confirmed:
            return ToolResult(
                success=False,
                message=(
                    "This action requires user confirmation "
                    "before it can be executed."
                ),
                errors=[
                    (
                        f"Tool '{tool_slug}' requires "
                        "confirmation."
                    ),
                ],
                metadata={
                    "confirmation_required": True,
                    "tool_slug": tool_slug,
                    "arguments": arguments,
                },
            )

        # ---------------------------------------------------------
        # Execute
        # ---------------------------------------------------------

        try:
            result = tool.execute(
                arguments=arguments,
                context=context,
            )

        except Exception as exc:
            logger.exception(
                "Tool execution failed: %s",
                tool_slug,
            )

            return ToolResult(
                success=False,
                message=(
                    "An error occurred while executing "
                    "the requested action."
                ),
                errors=[
                    str(exc),
                ],
            )

        # ---------------------------------------------------------
        # Ensure correct return type
        # ---------------------------------------------------------

        if not isinstance(result, ToolResult):
            logger.error(
                "Tool '%s' returned invalid result type: %s",
                tool_slug,
                type(result).__name__,
            )

            return ToolResult(
                success=False,
                message="Tool returned an invalid result.",
                errors=[
                    "AI tools must return ToolResult.",
                ],
            )

        return result