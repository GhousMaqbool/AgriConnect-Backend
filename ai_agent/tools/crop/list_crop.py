from __future__ import annotations

from crops.models import Crop

from ai_agent.tools.base import BaseTool
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_metadata import ToolMetadata
from ai_agent.types.tool_result import ToolResult


class ListCropTool(BaseTool):
    """
    List crops belonging to the current farmer.
    """

    metadata = ToolMetadata(
        name="List Crops",
        slug="crop.list",
        description=(
            "View and list crop listings that already exist "
            "for the current farmer. "
            "Use this tool ONLY when the farmer wants to see, "
            "view, display, browse, or check their existing crops. "
            "Do NOT use this tool when the farmer wants to add, "
            "create, sell, or list a new crop for sale."
        ),
        category="crop",
        allowed_roles=("farmer",),
        screens=(
            "farmer_dashboard",
            "my_crops",
        ),
        read_only=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": [
                        "active",
                        "sold_out",
                        "draft",
                    ],
                    "description": (
                        "Filter crops by status."
                    ),
                },
                "category": {
                    "type": "string",
                    "enum": [
                        "vegetables",
                        "fruits",
                        "grains",
                        "pulses",
                        "cotton",
                        "sugarcane",
                        "other",
                    ],
                    "description": (
                        "Filter crops by category."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "description": (
                        "Maximum number of crops to return."
                    ),
                },
            },
        },
    )

    def execute(
        self,
        *,
        arguments: dict,
        context: ToolContext,
    ) -> ToolResult:

        queryset = Crop.objects.filter(
            farmer=context.user,
        )

        status = arguments.get("status")
        if status:
            queryset = queryset.filter(
                status=status,
            )

        category = arguments.get("category")
        if category:
            queryset = queryset.filter(
                category=category,
            )

        limit = arguments.get(
            "limit",
            20,
        )

        queryset = queryset.order_by(
            "-created_at",
        )[:limit]

        crops = []

        for crop in queryset:

            crops.append(
                {
                    "id": crop.id,
                    "name": crop.name,
                    "category": crop.category,
                    "status": crop.status,
                    "quantity": float(crop.quantity),
                    "unit": crop.unit,
                    "price_per_unit": float(
                        crop.price_per_unit
                    ),
                    "location": crop.farm_location,
                    "organic": crop.is_organic,
                    "delivery_available": (
                        crop.is_delivery_available
                    ),
                    "premium_grade": (
                        crop.is_premium_grade
                    ),
                    "estimated_harvest_date": (
                        crop.estimated_harvest_date.isoformat()
                        if crop.estimated_harvest_date
                        else None
                    ),
                    "created_at": (
                        crop.created_at.isoformat()
                    ),
                }
            )

        return ToolResult(
            success=True,
            message=f"Found {len(crops)} crop(s).",
            data={
                "count": len(crops),
                "filters": {
                    "status": status,
                    "category": category,
                    "limit": limit,
                },
                "crops": crops,
            },
            metadata={
                "action": {
                    "type": "navigate",
                    "target": "my_crops",
                },
            },
        )