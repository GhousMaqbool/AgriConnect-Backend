from __future__ import annotations

from ai_agent.models import Conversation
from ai_agent.repositories.conversation_repository import (
    ConversationRepository,
)


class MemoryService:
    """
    Handles conversation memory for the AI Agent.
    """

    def __init__(
        self,
        repository: ConversationRepository,
    ) -> None:
        self.repository = repository

    # ------------------------------------------------------------------
    # Conversation
    # ------------------------------------------------------------------

    def get_or_create(
        self,
        *,
        conversation_id: str | None,
        user,
    ) -> Conversation:
        """
        Get an existing conversation or create a new one.
        """

        return self.repository.get_or_create(
            conversation_id=conversation_id,
            user=user,
        )

    # ------------------------------------------------------------------
    # Load Memory
    # ------------------------------------------------------------------

    def load(
        self,
        *,
        conversation: Conversation,
        limit: int = 20,
    ) -> list[dict]:
        """
        Load conversation history.
        """

        return self.repository.load_messages(
            conversation=conversation,
            limit=limit,
        )

    # ------------------------------------------------------------------
    # Save Message
    # ------------------------------------------------------------------

    def save(
        self,
        *,
        conversation: Conversation,
        role: str,
        content: str,
        payload: dict | None = None,
        tool_slug: str = "",
    ) -> None:
        """
        Save a conversation message.
        """

        self.repository.save_message(
            conversation=conversation,
            role=role,
            content=content,
            payload=payload,
            tool_slug=tool_slug,
        )

    # ------------------------------------------------------------------
    # Clear Memory
    # ------------------------------------------------------------------

    def clear(
        self,
        *,
        conversation: Conversation,
    ) -> None:
        """
        Delete conversation history.
        """

        self.repository.clear(
            conversation=conversation,
        )