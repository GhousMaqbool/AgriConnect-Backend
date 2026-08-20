from __future__ import annotations

from decimal import Decimal, InvalidOperation

from crops.models import Crop

from ai_agent.tools.base import BaseTool
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_metadata import ToolMetadata
from ai_agent.types.tool_result import ToolResult


class CreateCropTool(BaseTool):
    """
    Create a new crop listing for the current farmer.
    """

    metadata = ToolMetadata(
        name="Create Crop",
        slug="crop.create",
        description=(
            "Create a NEW crop listing for the current farmer. "
            "Use this tool when the farmer wants to add, create, "
            "sell, or put a new crop up for sale on AgriConnect. "
            "Do NOT use this tool when the farmer only wants to "
            "view, show, display, browse, or check existing crops. "
            "When creating a crop, all required information must be "
            "collected before execution and the farmer must explicitly "
            "confirm the final crop details before this tool is executed."
        ),
        category="crop",
        allowed_roles=("farmer",),
        screens=(
            "farmer_dashboard",
            "my_crops",
            "add_crop",
        ),
        read_only=False,
        requires_confirmation=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Name of the crop.",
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
                    "description": "Crop category.",
                },
                "description": {
                    "type": "string",
                    "description": "Optional crop description.",
                },
                "quantity": {
                    "type": "number",
                    "description": "Available crop quantity.",
                },
                "unit": {
                    "type": "string",
                    "enum": [
                        "kg",
                        "ton",
                        "box",
                        "bundle",
                        "bag",
                    ],
                    "description": "Unit of crop quantity.",
                },
                "price_per_unit": {
                    "type": "number",
                    "description": "Price for one quantity unit.",
                },
                "farm_location": {
                    "type": "string",
                    "description": "Location of the farm.",
                },
                "estimated_harvest_date": {
                    "type": "string",
                    "description": (
                        "Optional estimated harvest date "
                        "in YYYY-MM-DD format."
                    ),
                },
                "is_organic": {
                    "type": "boolean",
                    "description": "Whether the crop is organic.",
                },
                "is_delivery_available": {
                    "type": "boolean",
                    "description": (
                        "Whether delivery is available."
                    ),
                },
                "is_premium_grade": {
                    "type": "boolean",
                    "description": (
                        "Whether the crop is premium grade."
                    ),
                },
            },
            "required": [
                "name",
                "category",
                "quantity",
                "unit",
                "price_per_unit",
                "farm_location",
            ],
        },
    )

    def validate(
        self,
        arguments: dict,
    ) -> None:
        """
        Validate crop creation arguments.
        """

        required_fields = (
            "name",
            "category",
            "quantity",
            "unit",
            "price_per_unit",
            "farm_location",
        )

        for field in required_fields:
            value = arguments.get(field)

            if value is None or value == "":
                raise ValueError(
                    f"'{field}' is required."
                )

        # ---------------------------------------------------------
        # Name
        # ---------------------------------------------------------

        if not isinstance(arguments["name"], str):
            raise ValueError(
                "'name' must be a string."
            )

        if len(arguments["name"].strip()) > 120:
            raise ValueError(
                "'name' must not exceed 120 characters."
            )

        # ---------------------------------------------------------
        # Quantity
        # ---------------------------------------------------------

        try:
            quantity = Decimal(
                str(arguments["quantity"])
            )
        except (InvalidOperation, ValueError):
            raise ValueError(
                "'quantity' must be a valid number."
            )

        if quantity <= 0:
            raise ValueError(
                "'quantity' must be greater than zero."
            )

        # ---------------------------------------------------------
        # Price
        # ---------------------------------------------------------

        try:
            price = Decimal(
                str(arguments["price_per_unit"])
            )
        except (InvalidOperation, ValueError):
            raise ValueError(
                "'price_per_unit' must be a valid number."
            )

        if price <= 0:
            raise ValueError(
                "'price_per_unit' must be greater than zero."
            )

        # ---------------------------------------------------------
        # Location
        # ---------------------------------------------------------

        if not isinstance(
            arguments["farm_location"],
            str,
        ):
            raise ValueError(
                "'farm_location' must be a string."
            )

        if len(
            arguments["farm_location"].strip()
        ) > 255:
            raise ValueError(
                "'farm_location' must not exceed 255 characters."
            )

        # ---------------------------------------------------------
        # Harvest date
        # ---------------------------------------------------------

        harvest_date = arguments.get(
            "estimated_harvest_date"
        )

        if harvest_date:
            from datetime import date

            try:
                date.fromisoformat(
                    harvest_date,
                )
            except (TypeError, ValueError):
                raise ValueError(
                    "'estimated_harvest_date' must use "
                    "YYYY-MM-DD format."
                )

    def execute(
        self,
        *,
        arguments: dict,
        context: ToolContext,
    ) -> ToolResult:
        """
        Create the crop after validation and confirmation.
        """

        # ---------------------------------------------------------
        # Parse optional harvest date
        # ---------------------------------------------------------

        harvest_date = arguments.get(
            "estimated_harvest_date"
        )

        # ---------------------------------------------------------
        # Create crop
        # ---------------------------------------------------------

        crop = Crop.objects.create(
            farmer=context.user,
            name=arguments["name"].strip(),
            category=arguments["category"],
            description=arguments.get(
                "description",
                "",
            ),
            quantity=Decimal(
                str(arguments["quantity"])
            ),
            unit=arguments["unit"],
            price_per_unit=Decimal(
                str(arguments["price_per_unit"])
            ),
            farm_location=arguments[
                "farm_location"
            ].strip(),
            estimated_harvest_date=harvest_date,
            is_organic=arguments.get(
                "is_organic",
                False,
            ),
            is_delivery_available=arguments.get(
                "is_delivery_available",
                False,
            ),
            is_premium_grade=arguments.get(
                "is_premium_grade",
                False,
            ),
        )

        return ToolResult(
            success=True,
            message=(
                f"Crop '{crop.name}' was created successfully."
            ),
            data={
                "crop": {
                    "id": crop.id,
                    "name": crop.name,
                    "category": crop.category,
                    "quantity": float(crop.quantity),
                    "unit": crop.unit,
                    "price_per_unit": float(
                        crop.price_per_unit
                    ),
                    "farm_location": crop.farm_location,
                    "status": crop.status,
                    "is_organic": crop.is_organic,
                    "is_delivery_available": (
                        crop.is_delivery_available
                    ),
                    "is_premium_grade": (
                        crop.is_premium_grade
                    ),
                    "estimated_harvest_date": (
                        crop.estimated_harvest_date.isoformat()
                        if crop.estimated_harvest_date
                        else None
                    ),
                },
            },
        )