from __future__ import annotations

from django.conf import settings

from ai_agent.adapters.gemini_adapter import GeminiAdapter
from ai_agent.executor import ToolExecutor
from ai_agent.registry import ToolRegistry
from ai_agent.repositories.conversation_repository import (
    ConversationRepository,
)
from ai_agent.services.context_service import ContextService
from ai_agent.services.llm_service import LLMService
from ai_agent.services.prompt_service import PromptService

from ai_agent.tools.crop.create_crop import CreateCropTool
from ai_agent.tools.crop.list_crop import ListCropTool


class AIContainer:
    """
    Dependency Injection container for the AI Agent.

    Creates and wires together all AI services.
    """

    def __init__(self) -> None:

        # ---------------------------------------------------------
        # Adapter
        # ---------------------------------------------------------

        self.adapter = GeminiAdapter(
            api_key=settings.GEMINI_API_KEY,
            model=settings.GEMINI_MODEL,
        )

        # ---------------------------------------------------------
        # Registry
        # ---------------------------------------------------------

        self.registry = ToolRegistry()

        self._register_tools()

        # ---------------------------------------------------------
        # Executor
        # ---------------------------------------------------------

        self.executor = ToolExecutor(
            registry=self.registry,
        )

        # ---------------------------------------------------------
        # Services
        # ---------------------------------------------------------

        self.prompt_service = PromptService()

        self.context_service = ContextService()

        self.conversation_repository = (
            ConversationRepository()
        )

        self.llm_service = LLMService(
            adapter=self.adapter,
            registry=self.registry,
            executor=self.executor,
            conversation_repository=self.conversation_repository,
        )

    # ---------------------------------------------------------
    # Tool Registration
    # ---------------------------------------------------------

    def _register_tools(self) -> None:
        """
        Register all AI tools.
        """

        self.registry.register(
            ListCropTool(),
        )

        self.registry.register(
            CreateCropTool(),
        )