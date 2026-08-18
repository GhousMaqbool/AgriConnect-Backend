from __future__ import annotations

from datetime import datetime

from ai_agent.prompts.buyer_prompt import BUYER_PROMPT
from ai_agent.prompts.farmer_prompt import FARMER_PROMPT
from ai_agent.prompts.system_prompt import SYSTEM_PROMPT
from ai_agent.types.prompt_bundle import PromptBundle
from ai_agent.types.tool_context import ToolContext


class PromptService:
    """
    Builds prompts for the AI Agent.
    """

    # ------------------------------------------------------------------
    # System Prompt
    # ------------------------------------------------------------------

    def build_system_prompt(
        self,
        *,
        context: ToolContext,
    ) -> str:
        """
        Build the static system prompt.
        """

        role = getattr(
            getattr(context.user, "profile", None),
            "role",
            "",
        ).lower()

        role_prompt = ""

        if role == "farmer":
            role_prompt = FARMER_PROMPT

        elif role == "buyer":
            role_prompt = BUYER_PROMPT

        return "\n\n".join(
            [
                SYSTEM_PROMPT,
                role_prompt,
            ]
        )

    # ------------------------------------------------------------------
    # Runtime Prompt
    # ------------------------------------------------------------------

    def build_runtime_prompt(
        self,
        *,
        context: ToolContext,
    ) -> str:
        """
        Build runtime prompt.
        """

        return f"""
Current Screen: {context.current_screen}

Current Language: {context.language}

Conversation ID: {context.conversation_id}

Request ID: {context.request_id}

Current Time: {datetime.now().isoformat()}

Selected Entities:
{context.selected_entities}

Application Context:
{context.app_context}
""".strip()

    # ------------------------------------------------------------------
    # Complete Prompt Bundle
    # ------------------------------------------------------------------

    def build(
        self,
        *,
        context: ToolContext,
    ) -> PromptBundle:
        """
        Build all prompts required for one AI request.
        """

        return PromptBundle(
            system_prompt=self.build_system_prompt(
                context=context,
            ),
            runtime_prompt=self.build_runtime_prompt(
                context=context,
            ),
        )