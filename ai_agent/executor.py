from __future__ import annotations

import logging
from typing import Any

from ai_agent.registry import ToolRegistry
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_result import ToolResult

logger = logging.getLogger(__name__)


class ToolExecutor:
    """
    Executes AI tools safely.
    """

    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry

    def execute(
        self,
        *,
        tool_slug: str,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> ToolResult:
        """
        Execute a registered tool.
        """

        try:
            tool = self.registry.get(tool_slug)
        except KeyError:
            return ToolResult(
                success=False,
                message="Tool not found.",
                errors=[f"Unknown tool '{tool_slug}'."],
            )

        # Permission Check
        if not tool.can_execute(context):
            return ToolResult(
                success=False,
                message="Permission denied.",
                errors=[
                    f"User cannot execute '{tool.slug}'."
                ],
            )

        # Validation
        try:
            tool.validate(arguments)
        except Exception as exc:
            logger.exception(
                "Validation failed for '%s'.",
                tool.slug,
            )

            return ToolResult(
                success=False,
                message="Validation failed.",
                errors=[str(exc)],
            )

        # Execute
        try:
            logger.info(
                "Executing tool '%s'.",
                tool.slug,
            )

            result = tool.execute(
                arguments=arguments,
                context=context,
            )

            logger.info(
                "Tool '%s' executed successfully.",
                tool.slug,
            )

            return result

        except Exception as exc:
            logger.exception(
                "Execution failed for '%s'.",
                tool.slug,
            )

            return ToolResult(
                success=False,
                message="Tool execution failed.",
                errors=[str(exc)],
                metadata={
                    "tool": tool.slug,
                },
            )