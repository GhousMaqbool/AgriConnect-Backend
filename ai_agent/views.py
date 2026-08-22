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
            # Get / create conversation
            # -----------------------------------------------------

            conversation = repository.get_or_create(
                conversation_id=conversation_id,
                user=user,
            )

            clean_message = message.strip()

            # -----------------------------------------------------
            # Check pending confirmation
            # -----------------------------------------------------

            pending = repository.get_pending_confirmation(
                conversation=conversation,
            )

            # -----------------------------------------------------
            # Confirmation response
            # -----------------------------------------------------

            if pending is not None:

                confirmation = self._detect_confirmation(
                    clean_message,
                )

                # =================================================
                # USER CONFIRMED
                # =================================================

                if confirmation is True:

                    logger.info(
                        "User confirmed pending tool '%s'.",
                        pending.payload.get("tool_slug"),
                    )

                    tool_slug = pending.payload.get(
                        "tool_slug",
                    )

                    arguments = pending.payload.get(
                        "arguments",
                        {},
                    )

                    # ---------------------------------------------
                    # Save user's confirmation
                    # ---------------------------------------------

                    repository.save_message(
                        conversation=conversation,
                        role="user",
                        content=clean_message,
                    )

                    # ---------------------------------------------
                    # Build context
                    # ---------------------------------------------

                    context = ToolContext(
                        user=user,
                        conversation_id=str(
                            conversation.id,
                        ),
                        current_screen=current_screen,
                        language=language,
                    )

                    # ---------------------------------------------
                    # Execute confirmed tool
                    # ---------------------------------------------

                    result = container.executor.execute(
                        tool_slug=tool_slug,
                        arguments=arguments,
                        context=context,
                        confirmed=True,
                    )

                    logger.info(
                        "Confirmed tool result: %s",
                        result,
                    )

                    # ---------------------------------------------
                    # Clear pending confirmation
                    # ---------------------------------------------

                    repository.clear_pending_confirmation(
                        conversation=conversation,
                    )

                    # ---------------------------------------------
                    # Clear crop draft
                    # ---------------------------------------------

                    if tool_slug == "crop.create":
                        repository.clear_crop_creation_state(
                            conversation=conversation,
                        )
                    else:
                        repository.clear_pending_confirmation(
                            conversation=conversation,
                        )

                    # ---------------------------------------------
                    # Success
                    # ---------------------------------------------

                    if result.success:

                        if language == "ur":
                            success_message = (
                                result.message
                                .replace(
                                    "Crop",
                                    "فصل",
                                )
                                .replace(
                                    "was created successfully.",
                                    "کامیابی سے لسٹ ہو گئی ہے۔",
                                )
                            )
                        else:
                            success_message = result.message

                        repository.save_message(
                            conversation=conversation,
                            role="assistant",
                            content=success_message,
                        )

                        return Response(
                            {
                                "success": True,
                                "message": success_message,
                                "conversation_id": str(
                                    conversation.id,
                                ),
                                "action": {
                                    "type": "navigate",
                                    "target": "my_crops",
                                },
                            },
                            status=status.HTTP_200_OK,
                        )

                    # ---------------------------------------------
                    # Execution failed
                    # ---------------------------------------------

                    repository.save_message(
                        conversation=conversation,
                        role="assistant",
                        content=result.message,
                    )

                    return Response(
                        {
                            "success": False,
                            "message": result.message,
                            "conversation_id": str(
                                conversation.id,
                            ),
                            "errors": result.errors,
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                # =================================================
                # USER CANCELLED
                # =================================================

                if confirmation is False:

                    logger.info(
                        "User cancelled pending tool '%s'.",
                        pending.payload.get("tool_slug"),
                    )

                    repository.save_message(
                        conversation=conversation,
                        role="user",
                        content=clean_message,
                    )

                    repository.clear_crop_creation_state(
                        conversation=conversation,
                    )

                    if language == "ur":
                        cancel_message = (
                            "ٹھیک ہے، میں نے فصل کی لسٹنگ منسوخ کر دی ہے۔"
                        )
                    else:
                        cancel_message = (
                            "Okay, I cancelled the crop listing."
                        )

                    repository.save_message(
                        conversation=conversation,
                        role="assistant",
                        content=cancel_message,
                    )

                    return Response(
                        {
                            "success": True,
                            "message": cancel_message,
                            "conversation_id": str(
                                conversation.id,
                            ),
                            "action": {
                                "type": "navigate",
                                "target": "farmer_dashboard",
                            },
                        },
                        status=status.HTTP_200_OK,
                    )

            # -----------------------------------------------------
            # Load conversation history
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
                content=clean_message,
            )

            # -----------------------------------------------------
            # Build runtime context
            # -----------------------------------------------------

            context = ToolContext(
                user=user,
                conversation_id=str(
                    conversation.id,
                ),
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
            # Build messages
            # -----------------------------------------------------

            messages = history + [
                {
                    "role": "user",
                    "content": clean_message,
                },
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

            response_text = ai_result.message

            # -----------------------------------------------------
            # Save assistant response
            # -----------------------------------------------------

            repository.save_message(
                conversation=conversation,
                role="assistant",
                content=response_text,
            )

            # -----------------------------------------------------
            # Response
            # -----------------------------------------------------

            return Response(
                {
                    "success": True,
                    "message": response_text,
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

    # =============================================================
    # Confirmation Detection
    # =============================================================

    @staticmethod
    def _detect_confirmation(
        message: str,
    ) -> bool | None:
        """
        Return:

        True  -> user confirmed
        False -> user cancelled
        None  -> message is not a clear confirmation/cancellation
        """

        normalized = (
            message
            .strip()
            .lower()
            .replace(".", "")
            .replace("!", "")
            .replace("،", "")
        )

        # ---------------------------------------------------------
        # English confirmation
        # ---------------------------------------------------------

        yes_words = {
            "yes",
            "yeah",
            "yep",
            "yup",
            "ok",
            "okay",
            "confirm",
            "confirmed",
            "create it",
            "do it",
            "go ahead",
            "yes create it",
        }

        # ---------------------------------------------------------
        # Urdu / Roman Urdu confirmation
        # ---------------------------------------------------------

        urdu_yes_words = {
            "haan",
            "han",
            "جی",
            "جی ہاں",
            "ہاں",
            "theek hai",
            "thik hai",
            "kar do",
            "bana do",
            "create kar do",
            "list kar do",
            "jee",
        }

        # ---------------------------------------------------------
        # English cancellation
        # ---------------------------------------------------------

        no_words = {
            "no",
            "nope",
            "cancel",
            "cancel it",
            "don't",
            "do not",
            "stop",
            "never mind",
        }

        # ---------------------------------------------------------
        # Urdu / Roman Urdu cancellation
        # ---------------------------------------------------------

        urdu_no_words = {
            "nahi",
            "nahin",
            "نہیں",
            "نہيں",
            "cancel kar do",
            "mat karo",
            "rehne do",
            "chor do",
            "chhor do",
        }

        if normalized in yes_words:
            return True

        if normalized in urdu_yes_words:
            return True

        if normalized in no_words:
            return False

        if normalized in urdu_no_words:
            return False

        return None
