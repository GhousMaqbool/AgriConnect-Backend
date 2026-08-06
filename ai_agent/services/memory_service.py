from __future__ import annotations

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

    def load(
        self,
        conversation_id: str | None,
    ) -> list[dict]:
        """
        Load conversation history.
        """

        if conversation_id is None:
            return []

        return self.repository.load_messages(
            conversation_id,
        )

    def save(
        self,
        conversation_id: str,
        role: str,
        content: str,
    ) -> None:
        """
        Save one conversation message.
        """

        self.repository.save_message(
            conversation_id=conversation_id,
            role=role,
            content=content,
        )

    def clear(
        self,
        conversation_id: str,
    ) -> None:
        """
        Delete conversation history.
        """

        self.repository.clear(
            conversation_id,
        )