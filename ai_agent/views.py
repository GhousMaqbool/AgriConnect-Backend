from __future__ import annotations

import logging

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_agent.container import AIContainer
from ai_agent.types.tool_context import ToolContext


logger = logging.getLogger(__name__)


class AIChatView(APIView):
    """
    Main API endpoint for AgriConnect AI Assistant.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user

        message = request.data.get("message")
        conversation_id = request.data.get("conversation_id")
        current_screen = request.data.get("current_screen")
        language = request.data.get(
            "language",
            "en",
        )

        # ---------------------------------------------------------
        # Validate language
        # ---------------------------------------------------------
        if language not in ("en", "ur"):
            language = "en"

        # ---------------------------------------------------------
        # Validate message
        # ---------------------------------------------------------
        if not isinstance(message, str) or not message.strip():
            return Response(
                {
                    "success": False,
                    "message": "Message is required.",
                    "errors": [
                        "The 'message' field must contain text.",
                    ],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ---------------------------------------------------------
        # Validate conversation ID
        # ---------------------------------------------------------

        if conversation_id is not None and not isinstance(
            conversation_id,
            str,
        ):
            return Response(
                {
                    "success": False,
                    "message": "Invalid conversation_id.",
                    "errors": [
                        "conversation_id must be a string.",
                    ],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            # -----------------------------------------------------
            # Container
            # -----------------------------------------------------

            container = AIContainer()

            repository = container.conversation_repository

            # -----------------------------------------------------
            # Get or create conversation
            # -----------------------------------------------------

            conversation = repository.get_or_create(
                conversation_id=conversation_id,
                user=user,
            )

            # -----------------------------------------------------
            # Load previous messages
            # -----------------------------------------------------

            history = repository.load_messages(
                conversation=conversation,
                limit=20,
            )

            # -----------------------------------------------------
            # Save current user message
            # -----------------------------------------------------

            repository.save_message(
                conversation=conversation,
                role="user",
                content=message.strip(),
            )

            # -----------------------------------------------------
            # Build runtime context
            # -----------------------------------------------------

            context = ToolContext(
                user=user,
                conversation_id=str(conversation.id),
                current_screen=current_screen,
                language=language,
            )

            # -----------------------------------------------------
            # Build prompts
            # -----------------------------------------------------

            prompt_bundle = container.prompt_service.build(
                context=context,
            )

            # -----------------------------------------------------
            # Build LLM messages
            # -----------------------------------------------------

            messages = history + [
                {
                    "role": "user",
                    "content": message.strip(),
                }
            ]

            # -----------------------------------------------------
            # Generate AI response
            # -----------------------------------------------------

            ai_result = container.llm_service.generate(
                system_prompt=prompt_bundle.system_prompt,
                messages=[
                    {
                        "role": "system",
                        "content": prompt_bundle.runtime_prompt,
                    },
                    *messages,
                ],
                context=context,
            )
            response = ai_result.message

            # -----------------------------------------------------
            # Save assistant response
            # -----------------------------------------------------

            repository.save_message(
                conversation=conversation,
                role="assistant",
                content=response,
            )

            # -----------------------------------------------------
            # Response
            # -----------------------------------------------------

            return Response(
                {
                    "success": True,
                    "message": response,
                    "conversation_id": str(
                        conversation.id,
                    ),
                    "action": ai_result.action,
                },
                status=status.HTTP_200_OK,
            )

        except Exception as exc:
            logger.exception(
                "AI chat request failed.",
            )

            return Response(
                {
                    "success": False,
                    "message": (
                        "Unable to process your request "
                        "right now."
                    ),
                    "errors": [
                        str(exc),
                    ],
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )