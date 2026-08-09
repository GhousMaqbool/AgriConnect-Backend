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

    # ---------------------------------------------------------
    # Messages
    # ---------------------------------------------------------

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

    # ---------------------------------------------------------
    # Pending Confirmation
    # ---------------------------------------------------------

    def save_pending_confirmation(
        self,
        *,
        conversation: Conversation,
        tool_slug: str,
        arguments: dict,
    ) -> ConversationMessage:
        """
        Save a pending tool confirmation.
        """

        return self.save_message(
            conversation=conversation,
            role="tool",
            content="Pending tool confirmation.",
            payload={
                "confirmation_required": True,
                "tool_slug": tool_slug,
                "arguments": arguments,
            },
            tool_slug=tool_slug,
        )

    def get_pending_confirmation(
        self,
        *,
        conversation: Conversation,
    ) -> ConversationMessage | None:
        """
        Return the latest pending confirmation.
        """

        return (
            conversation.messages
            .filter(
                role="tool",
                payload__confirmation_required=True,
            )
            .order_by("-created_at")
            .first()
        )

    def clear_pending_confirmation(
        self,
        *,
        conversation: Conversation,
    ) -> None:
        """
        Remove pending confirmation messages.
        """

        conversation.messages.filter(
            role="tool",
            payload__confirmation_required=True,
        ).delete()

    # ---------------------------------------------------------
    # Conversation
    # ---------------------------------------------------------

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