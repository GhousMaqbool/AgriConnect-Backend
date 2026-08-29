from __future__ import annotations

import logging

from ai_agent.adapters.base_adapter import BaseAdapter
from ai_agent.executor import ToolExecutor
from ai_agent.registry import ToolRegistry
from ai_agent.repositories.conversation_repository import (
    ConversationRepository,
)
from ai_agent.types.ai_generation_result import AIGenerationResult
from ai_agent.types.llm_response import LLMResponse
from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_result import ToolResult


logger = logging.getLogger(__name__)


class LLMService:
    """Coordinates communication between the LLM, Tool Registry, Tool Executor

    and Conversation Repository.
    """

    REQUIRED_CROP_FIELDS = (
        "name",
        "category",
        "quantity",
        "unit",
        "farm_location",
        "price_per_unit",
    )

    def __init__(
        self,
        *,
        adapter: BaseAdapter,
        registry: ToolRegistry,
        executor: ToolExecutor,
        conversation_repository: ConversationRepository,
    ) -> None:
        self._adapter = adapter
        self._registry = registry
        self._executor = executor
        self._conversation_repository = conversation_repository

    # =========================================================
    # Helper Methods
    # =========================================================

    @staticmethod
    def _is_chat_navigation_request(
        user_message: str,
    ) -> bool:
        message = user_message.strip().lower()

        chat_phrases = (
            "open chat",
            "open chats",
            "open the chat",
            "open the chats",
            "show chat",
            "show chats",
            "show the chat",
            "show the chats",
            "show chat screen",
            "show the chat screen",
            "go to chat",
            "go to chats",
            "go to chat screen",
            "open chat screen",
            "take me to chat",
            "take me to chats",
            "chat screen",
            "chats screen",
            "open my chat",
            "open my chats",
            "show my chat",
            "show my chats",
        )

        return any(
            phrase in message
            for phrase in chat_phrases
        )

    @staticmethod
    def _is_profile_navigation_request(
        user_message: str,
    ) -> bool:
        message = user_message.strip().lower()

        profile_phrases = (
            "open my profile",
            "show my profile",
            "go to my profile",
            "open profile",
            "show profile",
            "profile screen",
            "open the profile",
            "show the profile",
            "go to profile",
            "take me to profile",
        )

        return any(
            phrase in message
            for phrase in profile_phrases
        )

    @staticmethod
    def _is_inquiries_navigation_request(
        user_message: str,
    ) -> bool:
        message = user_message.strip().lower()

        inquiry_phrases = (
            # inquiries
            "open my inquiries",
            "show my inquiries",
            "go to my inquiries",
            "open inquiries",
            "show inquiries",
            "inquiry screen",
            "inquiries screen",
            "open the inquiries",
            "show the inquiries",
            "go to inquiries",
            "take me to inquiries",

            # singular inquiry
            "open my inquiry",
            "show my inquiry",
            "go to my inquiry",
            "open inquiry",
            "show inquiry",
            "open the inquiry",
            "show the inquiry",
            "go to inquiry",

            # common spoken/voice variants
            "open my enquiry",
            "show my enquiry",
            "go to my enquiry",
            "open enquiry",
            "show enquiry",
            "enquiry screen",
            "enquiries screen",
            "open my enquiries",
            "show my enquiries",
            "go to my enquiries",
            "open enquiries",
            "show enquiries",
            "go to enquiries",
            "take me to enquiries",
        )

        return any(
            phrase in message
            for phrase in inquiry_phrases
        )

    # =========================================================
    # Public API
    # =========================================================

    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict],
        context: ToolContext,
    ) -> AIGenerationResult:
        conversation = self._conversation_repository.get_or_create(
            conversation_id=context.conversation_id,
            user=context.user,
        )

        pending_confirmation = (
            self._conversation_repository.get_pending_confirmation(
                conversation=conversation,
            )
        )

        user_message = ""
        if messages:
            last_msg = messages[-1]
            if isinstance(last_msg, dict):
                user_message = str(last_msg.get("content", "")).strip().lower()

        # -----------------------------------------------------
        # Check Pending Confirmation Flow
        # -----------------------------------------------------
        if pending_confirmation:
            yes_words = {
                "yes",
                "yeah",
                "yep",
                "sure",
                "ok",
                "okay",
                "confirm",
                "proceed",
                "do it",
                "haan",
                "ہاں",
                "جی ہاں",
                "ٹھیک ہے",
                "کنفرم",
            }

            if user_message in yes_words:
                tool_slug = (
                    pending_confirmation.payload.get("tool_slug")
                    or pending_confirmation.tool_slug
                )
                arguments = pending_confirmation.payload.get("arguments", {})

                result = self._executor.execute(
                    tool_slug=tool_slug,
                    arguments=arguments,
                    context=context,
                    confirmed=True,
                )

                self._conversation_repository.clear_crop_creation_state(
                    conversation=conversation,
                )

                action = result.metadata.get("action")
                if not action and tool_slug == "crop.create" and result.success:
                    action = {
                        "type": "navigate",
                        "target": "my_crops",
                    }

                return AIGenerationResult(
                    message=result.message,
                    action=action,
                )

            # -------------------------------------------------
            # User cancelled
            # -------------------------------------------------
            no_words = {
                "no",
                "nope",
                "cancel",
                "cancel it",
                "don't",
                "do not",
                "haan nahi",
                "nahi",
                "nahin",
                "نہیں",
                "منسوخ",
                "منسوخ کر دو",
            }

            if user_message in no_words:
                self._conversation_repository.clear_crop_creation_state(
                    conversation=conversation,
                )

                language = getattr(
                    context,
                    "language",
                    "en",
                )

                if language == "ur":
                    message = "ٹھیک ہے، فصل کی لسٹنگ منسوخ کر دی گئی ہے۔"
                else:
                    message = "Okay, I cancelled the crop listing."

                return AIGenerationResult(
                    message=message,
                    action={
                        "type": "navigate",
                        "target": "farmer_dashboard",
                    },
                )

        # -----------------------------------------------------
        # Direct navigation
        # -----------------------------------------------------
        if self._is_chat_navigation_request(user_message):
            language = getattr(context, "language", "en")

            if language == "ur":
                message = "ٹھیک ہے، میں آپ کو چیٹ اسکرین پر لے جا رہا ہوں۔"
            else:
                message = "Sure, I’m opening your chat screen."

            return AIGenerationResult(
                message=message,
                action={
                    "type": "navigate",
                    "target": "chat",
                },
            )

        if self._is_profile_navigation_request(user_message):
            language = getattr(context, "language", "en")

            if language == "ur":
                message = "ٹھیک ہے، میں آپ کی پروفائل کھول رہا ہوں۔"
            else:
                message = "Sure, I’m opening your profile."

            return AIGenerationResult(
                message=message,
                action={
                    "type": "navigate",
                    "target": "profile",
                },
            )

        if self._is_inquiries_navigation_request(user_message):
            language = getattr(context, "language", "en")

            if language == "ur":
                message = "ٹھیک ہے، میں آپ کی انکوائریز کھول رہا ہوں۔"
            else:
                message = "Sure, I’m opening your inquiries."

            return AIGenerationResult(
                message=message,
                action={
                    "type": "navigate",
                    "target": "inquiries",
                },
            )

        # -----------------------------------------------------
        # Normal AI generation
        # -----------------------------------------------------
        tools = self._registry.tools_for_context(
            context,
        )

        response = self._adapter.generate(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            context=context,
        )

        return self._handle_response(
            response=response,
            context=context,
            is_crop_creation_request=self._is_crop_creation_request(
                messages,
            ),
        )

    # =========================================================
    # Response Handling
    # =========================================================

    def _handle_response(
        self,
        *,
        response: LLMResponse,
        context: ToolContext,
        is_crop_creation_request: bool = False,
    ) -> AIGenerationResult:
        # -----------------------------------------------------
        # No tool call
        # -----------------------------------------------------

        if response.tool_call is None:
            return AIGenerationResult(
                message=self._adapter.build_final_response(
                    response,
                ),
            )

        tool_call = response.tool_call

        logger.info(
            "AI requested tool '%s' with arguments: %s",
            tool_call.tool_slug,
            tool_call.arguments,
        )

        # -----------------------------------------------------
        # Crop creation
        # -----------------------------------------------------

        if tool_call.tool_slug == "crop.create":
            return self._handle_crop_create(
                response=response,
                context=context,
            )

        # -----------------------------------------------------
        # Other tools
        # -----------------------------------------------------

        tool_result = self._executor.execute(
            tool_slug=tool_call.tool_slug,
            arguments=tool_call.arguments,
            context=context,
        )

        return self._build_tool_response(
            response=response,
            tool_result=tool_result,
            action_override=(
                {
                    "type": "navigate",
                    "target": "add_crop",
                }
                if (
                    tool_call.tool_slug == "crop.list"
                    and is_crop_creation_request
                )
                else None
            ),
        )

    @staticmethod
    def _is_crop_creation_request(
        messages: list[dict],
    ) -> bool:
        for message in reversed(messages):
            if message.get("role") != "user":
                continue

            content = str(message.get("content", "")).lower()

            return any(
                phrase in content
                for phrase in (
                    "want to list",
                    "want to add",
                    "want to sell",
                    "create a crop",
                    "create crop",
                    "for sale",
                )
            )

        return False

    # =========================================================
    # Crop Creation
    # =========================================================

    def _handle_crop_create(
        self,
        *,
        response: LLMResponse,
        context: ToolContext,
    ) -> AIGenerationResult:
        conversation = self._conversation_repository.get_or_create(
            conversation_id=context.conversation_id,
            user=context.user,
        )

        # -----------------------------------------------------
        # Current arguments from Gemini
        # -----------------------------------------------------

        incoming_arguments = dict(
            response.tool_call.arguments,
        )

        logger.info(
            "Incoming crop arguments: %s",
            incoming_arguments,
        )

        # -----------------------------------------------------
        # Load previous crop draft
        # -----------------------------------------------------

        existing_draft = self._conversation_repository.get_crop_draft(
            conversation=conversation,
        )

        arguments = {}

        if existing_draft:
            arguments.update(
                existing_draft,
            )

        # -----------------------------------------------------
        # Merge new values
        # -----------------------------------------------------

        for key, value in incoming_arguments.items():
            if value is None:
                continue

            if isinstance(value, str) and not value.strip():
                continue

            arguments[key] = value

        logger.info(
            "Merged crop draft: %s",
            arguments,
        )

        # -----------------------------------------------------
        # Find missing required fields
        # -----------------------------------------------------

        missing_fields = [
            field
            for field in self.REQUIRED_CROP_FIELDS
            if (
                arguments.get(field) is None
                or arguments.get(field) == ""
                or (
                    field in {"quantity", "price_per_unit"}
                    and arguments.get(field) == 0
                )
            )
        ]

        # =====================================================
        # Missing information
        # =====================================================

        if missing_fields:
            next_field = missing_fields[0]

            logger.info(
                "Crop creation incomplete. Next field: %s",
                next_field,
            )

            # Save incomplete draft
            self._conversation_repository.save_crop_draft(
                conversation=conversation,
                arguments=arguments,
            )

            # -------------------------------------------------
            # Ask Gemini to ask ONLY the next field
            # -------------------------------------------------

            field_questions = {
                "name": "Ask the farmer only for the crop name.",
                "category": "Ask the farmer only for the crop category/type.",
                "quantity": "Ask the farmer only for the quantity of the crop.",
                "unit": (
                    "Ask the farmer only for the quantity unit (kg, ton, box,"
                    " bundle, or bag)."
                ),
                "price_per_unit": (
                    "Ask the farmer only for the price per quantity unit."
                ),
                "farm_location": "Ask the farmer only for the farm location.",
            }

            instruction = field_questions[next_field]

            logger.info(
                "Crop question instruction: %s",
                instruction,
            )

            # -------------------------------------------------
            # We don't execute the tool.
            # Instead, return a controlled question.
            # -------------------------------------------------

            language = getattr(
                context,
                "language",
                "en",
            )

            questions_en = {
                "name": "What is the crop name?",
                "category": "What type or category is the crop?",
                "quantity": "How much quantity do you have?",
                "unit": (
                    "What unit should I use: kg, ton, box, bundle, or bag?"
                ),
                "price_per_unit": "What price would you like to set per unit?",
                "farm_location": "What is your farm location?",
            }

            questions_ur = {
                "name": "فصل کا نام کیا ہے؟",
                "category": "یہ کس قسم کی فصل ہے؟",
                "quantity": "آپ کے پاس کتنی مقدار میں فصل ہے؟",
                "unit": (
                    "کون سا یونٹ استعمال کرنا ہے؟ کلو، ٹن، باکس، بنڈل یا بیگ؟"
                ),
                "price_per_unit": "آپ فی یونٹ کتنی قیمت رکھنا چاہتے ہیں؟",
                "farm_location": "آپ کے فارم کی لوکیشن کیا ہے؟",
            }

            if language == "ur":
                question = questions_ur[next_field]
            else:
                question = questions_en[next_field]

            # -------------------------------------------------
            # Navigate to Add Crop screen
            # -------------------------------------------------

            return AIGenerationResult(
                message=question,
                action={
                    "type": "navigate",
                    "target": "add_crop",
                },
            )

        # =====================================================
        # All required fields collected
        # =====================================================

        logger.info(
            "All required crop fields collected: %s",
            arguments,
        )

        # Save complete draft
        self._conversation_repository.save_crop_draft(
            conversation=conversation,
            arguments=arguments,
        )

        # -----------------------------------------------------
        # Check whether confirmation already exists
        # -----------------------------------------------------

        pending = self._conversation_repository.get_pending_confirmation(
            conversation=conversation,
        )

        if pending is not None:
            self._conversation_repository.clear_pending_confirmation(
                conversation=conversation,
            )
            pending = None

        if pending is None:
            logger.warning("=== CROP CONFIRMATION DEBUG ===")
            logger.warning("ARGS=%s", arguments)
            logger.warning(
                "TOOL REQUIRES CONFIRMATION=%s",
                self._executor.registry.get(
                    "crop.create"
                ).requires_confirmation,
            )

            confirmation_result = self._executor.execute(
                tool_slug="crop.create",
                arguments=arguments,
                context=context,
                confirmed=False,
            )

            logger.warning("=== CONFIRMATION RESULT DEBUG ===")
            logger.warning("success=%s", confirmation_result.success)
            logger.warning("message=%s", confirmation_result.message)
            logger.warning("metadata=%s", confirmation_result.metadata)

            logger.info(
                "CROP CONFIRMATION RESULT: success=%s message=%s metadata=%s",
                confirmation_result.success,
                confirmation_result.message,
                confirmation_result.metadata,
            )

            logger.info(
                "CROP CONFIRMATION REQUIRED: %s",
                confirmation_result.metadata.get(
                    "confirmation_required",
                    False,
                ),
            )

            if confirmation_result.metadata.get(
                "confirmation_required",
                False,
            ):
                self._conversation_repository.save_pending_confirmation(
                    conversation=conversation,
                    tool_slug="crop.create",
                    arguments=arguments,
                )

                language = getattr(
                    context,
                    "language",
                    "en",
                )

                name = arguments.get("name", "")
                category = arguments.get("category", "")
                quantity = arguments.get("quantity", "")
                unit = arguments.get("unit", "")
                price = arguments.get("price_per_unit", "")
                location = arguments.get("farm_location", "")

                if language == "ur":
                    confirmation_message = (
                        f"آپ {quantity} {unit} {name} کو {price} فی {unit} کی"
                        f" قیمت پر {location} سے لسٹ کرنا چاہتے ہیں۔ کیا میں یہ"
                        " فصل لسٹ کر دوں؟"
                    )
                else:
                    confirmation_message = (
                        f"You want to list {quantity} {unit} of {name}"
                        f" ({category}) at {price} per {unit} from {location}."
                        " Should I create this listing?"
                    )

                return AIGenerationResult(
                    message=confirmation_message,
                    action={
                        "type": "navigate",
                        "target": "add_crop",
                    },
                )

        # -----------------------------------------------------
        # Unexpected state
        # -----------------------------------------------------

        return AIGenerationResult(
            message="I could not prepare the crop listing for confirmation.",
        )

    # =========================================================
    # Generic Tool Response
    # =========================================================

    def _build_tool_response(
        self,
        *,
        response: LLMResponse,
        tool_result: ToolResult,
        action_override: dict | None = None,
    ) -> AIGenerationResult:
        final_response = self._adapter.continue_generation(
            response=response,
            tool_result=tool_result,
        )

        action = action_override or tool_result.metadata.get("action")

        return AIGenerationResult(
            message=self._adapter.build_final_response(
                final_response,
            ),
            action=action,
        )
