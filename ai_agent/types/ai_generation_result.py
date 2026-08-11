from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AIGenerationResult:
    """
    Final result returned by the AI agent.

    Contains the user-facing message and
    optional client-side action.
    """

    message: str

    action: dict[str, Any] | None = None