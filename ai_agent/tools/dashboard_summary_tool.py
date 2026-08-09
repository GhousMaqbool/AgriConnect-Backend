from __future__ import annotations

from django.db.models import Count

from crops.models import Crop

from ai_agent.tools.base import BaseTool
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_metadata import ToolMetadata
from ai_agent.types.tool_result import ToolResult


class DashboardSummaryTool(BaseTool):
    """
    Returns a summary of the current user's dashboard.
    """

    metadata = ToolMetadata(
        name="Dashboard Summary",
        slug="dashboard.summary",
        description=(
            "Return a summary of the current user's dashboard."
        ),
        category="dashboard",
        read_only=True,
        allowed_roles=("farmer",),
        screens=("farmer_dashboard",),
        parameters_schema={
            "type": "object",
            "properties": {},
        },
    )

    def execute(
        self,
        *,
        arguments: dict,
        context: ToolContext,
    ) -> ToolResult:

        user = context.user

        total_crops = Crop.objects.filter(
            farmer=user,
        ).count()

        active_crops = Crop.objects.filter(
            farmer=user,
            status="active",
        ).count()

        sold_crops = Crop.objects.filter(
            farmer=user,
            status="sold",
        ).count()

        return ToolResult(
            success=True,
            message="Dashboard summary generated.",
            data={
                "total_crops": total_crops,
                "active_crops": active_crops,
                "sold_crops": sold_crops,
            },
        )