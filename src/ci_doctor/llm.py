"""Pluggable LLM providers: ollama | gemini | groq. (Week 2)"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class LLMResponse:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLM(Protocol):
    def complete(self, system: str, user: str) -> LLMResponse: ...


class OllamaLLM:
    """TODO: POST {OLLAMA_HOST}/api/chat with httpx."""

    def __init__(self, model: str, host: str):
        self.model, self.host = model, host

    def complete(self, system: str, user: str) -> LLMResponse:
        raise NotImplementedError


def get_llm() -> LLM:
    from .config import settings

    if settings.llm_provider == "ollama":
        return OllamaLLM(settings.llm_model, settings.ollama_host)
    # TODO: GeminiLLM, GroqLLM (both have free tiers)
    raise ValueError(f"Unknown LLM_PROVIDER: {settings.llm_provider}")
