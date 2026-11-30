from __future__ import annotations

import json
from dataclasses import replace

import httpx
import pytest

from ci_doctor.llm import GeminiLLM, GroqLLM, LLMError, OllamaLLM, get_llm

KEY = "sekrit-key-123"


def make(handler, cls, *args, sleeps=None):
    obj = cls(*args, transport=httpx.MockTransport(handler))
    obj._sleep = (sleeps if sleeps is not None else []).append
    return obj


def test_ollama_payload_and_tokens():
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={
            "message": {"content": "<think>hmm</think>\nOK"},
            "prompt_eval_count": 7, "eval_count": 3})

    r = make(handler, OllamaLLM, "qwen3:4b", "http://h:1/").complete("SYS", "USR")
    assert seen["url"] == "http://h:1/api/chat"
    b = seen["body"]
    assert b["think"] is False and b["stream"] is False
    assert b["options"]["temperature"] == 0.2 and b["options"]["num_ctx"] == 8192
    assert [m["content"] for m in b["messages"]] == ["SYS", "USR"]
    assert (r.text, r.prompt_tokens, r.completion_tokens, r.model) == ("OK", 7, 3, "qwen3:4b")
    assert r.seconds >= 0


def test_ollama_unreachable_and_missing_model():
    def boom(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMError, match="ollama serve"):
        make(boom, OllamaLLM, "m", "http://h").complete("s", "u")

    with pytest.raises(LLMError, match="ollama pull m"):
        make(lambda r: httpx.Response(404, text="not found"), OllamaLLM, "m", "http://h").complete("s", "u")


def test_gemini_key_in_header_and_tokens():
    seen = {}

    def handler(req):
        seen["req"] = req
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "hi"}]}}],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2}})

    r = make(handler, GeminiLLM, "gemini-2.5-flash", KEY).complete("SYS", "USR")
    req = seen["req"]
    assert req.headers["x-goog-api-key"] == KEY
    assert KEY not in str(req.url)
    assert str(req.url).endswith("/models/gemini-2.5-flash:generateContent")
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "SYS"
    assert seen["body"]["contents"][0]["parts"][0]["text"] == "USR"
    assert (r.text, r.prompt_tokens, r.completion_tokens) == ("hi", 5, 2)


def test_groq_payload_and_tokens():
    seen = {}

    def handler(req):
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "<think>x</think>done"}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 4}})

    r = make(handler, GroqLLM, "llama-3.3-70b-versatile", KEY).complete("SYS", "USR")
    assert seen["auth"] == f"Bearer {KEY}"
    assert [m["role"] for m in seen["body"]["messages"]] == ["system", "user"]
    assert (r.text, r.prompt_tokens, r.completion_tokens) == ("done", 11, 4)


def test_retry_on_429_then_success_honours_retry_after():
    calls, sleeps = [], []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "100"}, text="slow down")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    r = make(handler, GroqLLM, "m", KEY, sleeps=sleeps).complete("s", "u")
    assert r.text == "ok" and len(calls) == 2
    assert sleeps == [30.0]  # capped


def test_retries_exhausted_and_error_hides_key():
    sleeps = []

    def handler(req):
        return httpx.Response(503, text=f"overloaded for {KEY}")

    with pytest.raises(LLMError) as ei:
        make(handler, GeminiLLM, "m", KEY, sleeps=sleeps).complete("s", "u")
    assert "503" in str(ei.value) and KEY not in str(ei.value)
    assert len(sleeps) == 3


def test_other_http_error_and_no_key_leak():
    def handler(req):
        return httpx.Response(401, text=f"bad key {KEY}")

    with pytest.raises(LLMError) as ei:
        make(handler, GroqLLM, "m", KEY).complete("s", "u")
    assert "401" in str(ei.value) and KEY not in str(ei.value)


def test_get_llm_missing_key_and_defaults(monkeypatch):
    from ci_doctor import config

    def use(gemini="", groq=""):
        monkeypatch.setattr(config, "settings", replace(config.settings, gemini_api_key=gemini, groq_api_key=groq))

    use()
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        get_llm("gemini")
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        get_llm("groq")

    use("k", "k")
    assert get_llm("gemini", "qwen3:4b").model == "gemini-2.5-flash"
    assert get_llm("groq", "qwen3:4b").model == "llama-3.3-70b-versatile"
    assert get_llm("groq", "other-model").model == "other-model"
    assert get_llm("ollama", "qwen3:4b").model == "qwen3:4b"
    with pytest.raises(LLMError):
        get_llm("nope")
