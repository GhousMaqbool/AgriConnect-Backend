from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ai_agent.types.ai_action import AIAction
from ai_agent.types.tool_call import ToolCall


@dataclass
class LLMResponse:
    """
    Provider-independent response returned by an LLM.
    """

    text: str | None = None

    tool_call: ToolCall | None = None

    action: AIAction | None = None

    finish_reason: str | None = None

    raw_response: Any = None

    provider_context: dict[str, Any] = field(
        default_factory=dict,
    )