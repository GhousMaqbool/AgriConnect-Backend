from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolResult:
    """
    Standard response returned by every AI tool.
    """

    success: bool

    message: str

    data: dict[str, Any] = field(
        default_factory=dict,
    )

    errors: list[str] = field(
        default_factory=list,
    )

    metadata: dict[str, Any] = field(
        default_factory=dict,
    )