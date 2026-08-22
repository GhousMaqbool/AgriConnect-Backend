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
            if message.role in ("user", "assistant")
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

        # Only one confirmation should be pending.
        self.clear_pending_confirmation(
            conversation=conversation,
        )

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
    # Crop Draft
    # ---------------------------------------------------------

    def save_crop_draft(
        self,
        *,
        conversation: Conversation,
        arguments: dict,
    ) -> ConversationMessage:
        """
        Save the current incomplete crop creation draft.
        """

        conversation.messages.filter(
            role="tool",
            payload__crop_draft=True,
        ).delete()

        return self.save_message(
            conversation=conversation,
            role="tool",
            content="Crop creation draft.",
            payload={
                "crop_draft": True,
                "arguments": arguments,
            },
            tool_slug="crop.create",
        )

    def get_crop_draft(
        self,
        *,
        conversation: Conversation,
    ) -> dict | None:
        """
        Return the latest crop creation draft.
        """

        message = (
            conversation.messages
            .filter(
                role="tool",
                payload__crop_draft=True,
            )
            .order_by("-created_at")
            .first()
        )

        if message is None:
            return None

        return message.payload.get(
            "arguments",
            {},
        )

    def clear_crop_draft(
        self,
        *,
        conversation: Conversation,
    ) -> None:
        """
        Remove the current crop creation draft.
        """

        conversation.messages.filter(
            role="tool",
            payload__crop_draft=True,
        ).delete()

    def clear_crop_creation_state(
        self,
        *,
        conversation: Conversation,
    ) -> None:
        """
        Clear the complete crop creation state.

        Used when the farmer:
        - cancels crop creation
        - successfully creates the crop
        """

        self.clear_crop_draft(
            conversation=conversation,
        )

        self.clear_pending_confirmation(
            conversation=conversation,
        )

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
