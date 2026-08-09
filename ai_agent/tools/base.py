from __future__ import annotations

from abc import ABC, abstractmethod

from ai_agent.types.tool_context import ToolContext
from ai_agent.types.tool_metadata import ToolMetadata
from ai_agent.types.tool_result import ToolResult


class BaseTool(ABC):
    """
    Base class for all AI tools.
    """

    metadata: ToolMetadata

    def __init__(self) -> None:
        if not hasattr(self, "metadata"):
            raise ValueError(
                f"{self.__class__.__name__} must define 'metadata'."
            )

    # ------------------------------------------------------------------
    # Metadata
    # ------------------------------------------------------------------

    @property
    def name(self) -> str:
        return self.metadata.name

    @property
    def slug(self) -> str:
        return self.metadata.slug

    @property
    def category(self) -> str:
        return self.metadata.category

    @property
    def description(self) -> str:
        return self.metadata.description

    @property
    def parameters_schema(self) -> dict:
        return self.metadata.parameters_schema

    @property
    def allowed_roles(self) -> tuple[str, ...]:
        return self.metadata.allowed_roles

    @property
    def screens(self) -> tuple[str, ...]:
        return self.metadata.screens

    @property
    def read_only(self) -> bool:
        return self.metadata.read_only

    @property
    def requires_confirmation(self) -> bool:
        return self.metadata.requires_confirmation

    @property
    def enabled(self) -> bool:
        return self.metadata.enabled

    # ------------------------------------------------------------------
    # Permissions
    # ------------------------------------------------------------------

    def can_execute(
    self,
    context: ToolContext,
    ) -> bool:
        """
        Check whether the current user can execute the tool.
        """

        if not self.allowed_roles:
            return True

        user = context.user

        if user is None:
            return False

        role = getattr(
            getattr(user, "profile", None),
            "role",
            None,
        )

        return role in self.allowed_roles

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def validate(
        self,
        arguments: dict,
    ) -> None:
        """
        Override in child tools if validation is required.
        """

        return

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    @abstractmethod
    def execute(
        self,
        *,
        arguments: dict,
        context: ToolContext,
    ) -> ToolResult:
        """
        Execute the tool.
        """
        raise NotImplementedError