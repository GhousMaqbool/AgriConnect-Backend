from __future__ import annotations

from typing import Any

from ai_agent.models import Conversation, ConversationMessage


class ConversationRepository:
    """
    Handles persistence of AI conversations.
    """

    def get_or_create(
        self,
        *,
        conversation_id: str | None,
        user: Any,
    ) -> Conversation:
        """
        Return an existing conversation or create a new one.
        """

        if conversation_id:
            try:
                return Conversation.objects.get(
                    id=conversation_id,
                    user=user,
                )
            except Conversation.DoesNotExist:
                pass

        return Conversation.objects.create(
            user=user,
        )

    def load_messages(
        self,
        *,
        conversation: Conversation,
        limit: int = 20,
    ) -> list[dict]:
        """
        Load recent conversation history.
        """

        messages = (
            conversation.messages
            .order_by("-created_at")[:limit]
        )

        return [
            {
                "role": message.role,
                "content": message.content,
            }
            for message in reversed(messages)
        ]

    def save_message(
        self,
        *,
        conversation: Conversation,
        role: str,
        content: str,
        payload: dict | None = None,
        tool_slug: str = "",
    ) -> ConversationMessage:
        """
        Save one message.
        """

        return ConversationMessage.objects.create(
            conversation=conversation,
            role=role,
            content=content,
            payload=payload or {},
            tool_slug=tool_slug,
        )

    def clear(
        self,
        *,
        conversation: Conversation,
    ) -> None:
        """
        Delete all messages in a conversation.
        """

        conversation.messages.all().delete()

    def rename(
        self,
        *,
        conversation: Conversation,
        title: str,
    ) -> Conversation:
        """
        Rename a conversation.
        """

        conversation.title = title
        conversation.save(
            update_fields=["title"],
        )

        return conversation