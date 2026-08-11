from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AIAction:
    """
    Action requested by the AI for the client application.
    """

    type: str

    target: str

    parameters: dict[str, Any] = field(
        default_factory=dict,
    )