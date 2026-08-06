from __future__ import annotations

import uuid
from datetime import datetime

from ai_agent.types.tool_context import ToolContext


class ContextService:
    """
    Builds ToolContext for the AI Agent.
    """

    def build(
        self,
        *,
        request,
        current_screen: str,
        conversation_id: str | None = None,
        selected_entities: dict | None = None,
        app_context: dict | None = None,
    ) -> ToolContext:

        return ToolContext(
            user=request.user,
            request=request,
            request_id=str(uuid.uuid4()),
            timestamp=datetime.utcnow(),
            conversation_id=conversation_id,
            current_screen=current_screen,
            selected_entities=selected_entities or {},
            session={},
            app_context=app_context or {},
        )