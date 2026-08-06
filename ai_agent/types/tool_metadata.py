from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolMetadata:
    """
    Immutable metadata describing an AI tool.
    """

    name: str
    slug: str

    description: str

    category: str

    version: str = "1.0.0"

    enabled: bool = True

    allowed_roles: tuple[str, ...] = ()

    screens: tuple[str, ...] = ()

    read_only: bool = False

    requires_confirmation: bool = False

    parameters_schema: dict[str, Any] = field(default_factory=dict)