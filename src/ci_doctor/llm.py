"""Pluggable LLM providers (httpx, no vendor SDKs): ollama | gemini | groq."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

log = logging.getLogger(__name__)

TEMPERATURE = 0.2
MAX_RETRIES = 3
MAX_BACKOFF = 30.0
RETRY_STATUS = (429, 503)
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


@dataclass
class LLMResponse:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    model: str = ""


class LLMError(RuntimeError):
    """Any provider failure (network, HTTP status, bad response, missing key)."""


class LLM(Protocol):
    model: str

    def complete(self, system: str, user: str) -> LLMResponse: ...


def strip_think(text: str) -> str:
    """Remove <think>...</think> blocks (reasoning models)."""
    text = _THINK_RE.sub("", text)
    if "</think>" in text:  # opening tag missing (some qwen3 builds)
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


class _HTTPLLM:
    """Shared request/retry/logging logic; subclasses build payloads and parse replies."""

    provider = ""
    timeout = 120.0

    def __init__(
        self,
        model: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.model = model
        self._client = httpx.Client(transport=transport, timeout=self.timeout)
        self._sleep = sleep

    # -- hooks ---------------------------------------------------------
    def _request(self, system: str, user: str) -> tuple[str, dict[str, str], dict[str, Any]]:
        raise NotImplementedError

    def _parse(self, data: dict[str, Any]) -> tuple[str, int, int]:
        raise NotImplementedError

    def _hint(self, resp: httpx.Response) -> str:
        return ""

    def _secrets(self) -> list[str]:
        return []

    # -- shared --------------------------------------------------------
    def _scrub(self, msg: str) -> str:
        for s in self._secrets():
            if s:
                msg = msg.replace(s, "***")
        return msg

    def _post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> httpx.Response:
        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = self._client.post(url, headers=headers, json=payload)
            except httpx.ConnectError as e:
                raise LLMError(self._scrub(f"{self.provider}: cannot connect to {url} ({e}). "
                                           + self._connect_hint())) from None
            except httpx.HTTPError as e:
                raise LLMError(self._scrub(f"{self.provider}: request failed: {type(e).__name__}: {e}")) from None
            if resp.status_code in RETRY_STATUS and attempt < MAX_RETRIES:
                delay = min(self._retry_after(resp, 2.0 * 2**attempt), MAX_BACKOFF)
                log.warning("%s HTTP %s, retrying in %.1fs", self.provider, resp.status_code, delay)
                self._sleep(delay)
                continue
            return resp
        raise AssertionError("unreachable")

    @staticmethod
    def _retry_after(resp: httpx.Response, default: float) -> float:
        try:
            return max(0.0, float(resp.headers["Retry-After"]))
        except (KeyError, ValueError):
            return default

    def _connect_hint(self) -> str:
        return ""

    def complete(self, system: str, user: str) -> LLMResponse:
        url, headers, payload = self._request(system, user)
        start = time.monotonic()
        resp = self._post(url, headers, payload)
        if not resp.is_success:
            hint = self._hint(resp)
            body = resp.text[:300].replace("\n", " ")
            raise LLMError(self._scrub(f"{self.provider} HTTP {resp.status_code}: {body}{hint}"))
        try:
            text, ptok, ctok = self._parse(resp.json())
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise LLMError(f"{self.provider}: unexpected response shape ({type(e).__name__}: {e})") from None
        seconds = time.monotonic() - start
        out = LLMResponse(strip_think(text), ptok, ctok, seconds, self.model)
        log.info(
            "llm call provider=%s model=%s prompt_chars=%d prompt_tokens=%d completion_tokens=%d seconds=%.2f",
            self.provider, self.model, len(system) + len(user), ptok, ctok, seconds,
        )
        return out


class OllamaLLM(_HTTPLLM):
    provider = "ollama"
    timeout = 600.0

    def __init__(self, model: str, host: str, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep, num_ctx: int = 8192):
        super().__init__(model, transport, sleep)
        self.host, self.num_ctx = host.rstrip("/"), num_ctx

    def _connect_hint(self) -> str:
        return "Is `ollama serve` running?"

    def _hint(self, resp: httpx.Response) -> str:
        if resp.status_code == 404:
            return f" (model not pulled? run `ollama pull {self.model}`)"
        return ""

    def _request(self, system, user):
        payload = {
            "model": self.model,
            "stream": False,
            "think": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": TEMPERATURE, "num_ctx": self.num_ctx},
        }
        return f"{self.host}/api/chat", {}, payload

    def _parse(self, data):
        return (data["message"]["content"], data.get("prompt_eval_count", 0), data.get("eval_count", 0))


class GeminiLLM(_HTTPLLM):
    provider = "gemini"
    base = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, model: str, api_key: str, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        super().__init__(model, transport, sleep)
        self._key = api_key

    def _secrets(self):
        return [self._key]

    def _request(self, system, user):
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": TEMPERATURE},
        }
        return f"{self.base}/{self.model}:generateContent", {"x-goog-api-key": self._key}, payload

    def _parse(self, data):
        parts = data["candidates"][0]["content"]["parts"]
        usage = data.get("usageMetadata", {})
        return (
            "".join(p.get("text", "") for p in parts if not p.get("thought")),
            usage.get("promptTokenCount", 0),
            usage.get("candidatesTokenCount", 0),
        )


class GroqLLM(_HTTPLLM):
    provider = "groq"
    url = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self, model: str, api_key: str, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        super().__init__(model, transport, sleep)
        self._key = api_key

    def _secrets(self):
        return [self._key]

    def _request(self, system, user):
        payload = {
            "model": self.model,
            "temperature": TEMPERATURE,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        return self.url, {"Authorization": f"Bearer {self._key}"}, payload

    def _parse(self, data):
        usage = data.get("usage", {})
        return (
            data["choices"][0]["message"]["content"] or "",
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )


def get_llm(provider: str | None = None, model: str | None = None) -> LLM:
    """Build the configured provider; args override LLM_PROVIDER / LLM_MODEL."""
    from .config import settings

    provider = (provider or settings.llm_provider).lower()
    model = model or settings.llm_model
    if provider == "ollama":
        return OllamaLLM(model, settings.ollama_host, num_ctx=settings.ollama_num_ctx)
    if provider == "gemini":
        if not settings.gemini_api_key:
            raise LLMError("GEMINI_API_KEY is not set (add it to .env)")
        return GeminiLLM(DEFAULT_GEMINI_MODEL if ":" in model else model, settings.gemini_api_key)
    if provider == "groq":
        if not settings.groq_api_key:
            raise LLMError("GROQ_API_KEY is not set (add it to .env)")
        return GroqLLM(DEFAULT_GROQ_MODEL if ":" in model else model, settings.groq_api_key)
    raise LLMError(f"Unknown LLM_PROVIDER: {provider} (use ollama, gemini or groq)")
