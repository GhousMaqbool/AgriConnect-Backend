from __future__ import annotations

from django.conf import settings

from ai_agent.adapters.openai_adapter import OpenAIAdapter
from ai_agent.executor import ToolExecutor
from ai_agent.registry import ToolRegistry
from ai_agent.repositories.conversation_repository import (
    ConversationRepository,
)
from ai_agent.services.context_service import ContextService
from ai_agent.services.llm_service import LLMService
from ai_agent.services.memory_service import MemoryService
from ai_agent.services.message_builder_service import (
    MessageBuilderService,
)
from ai_agent.services.prompt_service import PromptService


class AIContainer:
    """
    Dependency Injection container for the AI module.
    """

    def __init__(self) -> None:

        # ----------------------------------------------------------
        # Registry
        # ----------------------------------------------------------

        self.registry = ToolRegistry()

        # ----------------------------------------------------------
        # Executor
        # ----------------------------------------------------------

        self.executor = ToolExecutor(
            registry=self.registry,
        )

        # ----------------------------------------------------------
        # Repository
        # ----------------------------------------------------------

        self.conversation_repository = ConversationRepository()

        # ----------------------------------------------------------
        # Services
        # ----------------------------------------------------------

        self.context_service = ContextService()

        self.memory_service = MemoryService(
            repository=self.conversation_repository,
        )

        self.prompt_service = PromptService()

        self.message_builder_service = MessageBuilderService()

        # ----------------------------------------------------------
        # Adapter
        # ----------------------------------------------------------

        self.adapter = OpenAIAdapter(
            api_key=settings.OPENAI_API_KEY,
            model=settings.OPENAI_MODEL,
        )

        # ----------------------------------------------------------
        # LLM
        # ----------------------------------------------------------

        self.llm_service = LLMService(
            adapter=self.adapter,
            registry=self.registry,
            executor=self.executor,
        )