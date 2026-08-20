from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolContext:
    user: Any

    conversation_id: str | None = None
    current_screen: str | None = None
    language: str = "en"

    selected_entities: dict[str, Any] | None = None

    session: dict[str, Any] = field(
        default_factory=dict,
    )

    app_context: dict[str, Any] = field(
        default_factory=dict,
    )

    request_id: str | None = None

    request: Any = None
    timestamp: Any = None