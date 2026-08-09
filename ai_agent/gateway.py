from __future__ import annotations

from ai_agent.container import AIContainer
from ai_agent.types.tool_context import ToolContext


class AIGateway:
    """
    Main entry point into the AI Agent.

    This class coordinates conversation loading,
    prompt generation and LLM execution.
    """

    def __init__(
        self,
        container: AIContainer | None = None,
    ) -> None:

        self.container = container or AIContainer()

    def chat(
        self,
        *,
        user,
        message: str,
        conversation_id: str | None = None,
        current_screen: str | None = None,
        selected_entities: dict | None = None,
        app_context: dict | None = None,
    ) -> tuple[str, str]:
        """
        Execute one AI request.

        Returns:
            (
                assistant_message,
                conversation_id,
            )
        """

        repository = self.container.conversation_repository

        conversation = repository.get_or_create(
            conversation_id=conversation_id,
            user=user,
        )

        repository.save_message(
            conversation=conversation,
            role="user",
            content=message,
        )

        history = repository.load_messages(
            conversation,
        )

        context = self.container.context_service.build(
            user=user,
            conversation=conversation,
            current_screen=current_screen,
            selected_entities=selected_entities,
            app_context=app_context,
        )

        prompts = self.container.prompt_service.build(
            context=context,
        )

        messages = [
            {
                "role": "system",
                "content": prompts.runtime_prompt,
            },
            *history,
        ]

        assistant_message = self.container.llm_service.generate(
            system_prompt=prompts.system_prompt,
            messages=messages,
            context=context,
        )

        repository.save_message(
            conversation=conversation,
            role="assistant",
            content=assistant_message,
        )

        return (
            assistant_message,
            str(conversation.id),
        )