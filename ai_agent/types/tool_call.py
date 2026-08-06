from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolCall:
    """
    Represents a tool call requested by the LLM.
    """

    call_id: str
    tool_slug: str
    arguments: dict[str, Any]