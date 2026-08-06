from dataclasses import dataclass


@dataclass(frozen=True)
class PromptBundle:
    """
    Contains all prompts required for a single LLM request.
    """

    system_prompt: str

    runtime_prompt: str