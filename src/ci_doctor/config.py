"""Settings loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    github_token: str = os.getenv("GITHUB_TOKEN", "")
    llm_provider: str = os.getenv("LLM_PROVIDER", "ollama")
    llm_model: str = os.getenv("LLM_MODEL", "qwen2.5-coder:7b")
    ollama_host: str = os.getenv("OLLAMA_HOST", "http://localhost:11434")
    ollama_num_ctx: int = int(os.getenv("OLLAMA_NUM_CTX", "8192"))  # prompts are ~2-4k tokens
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    max_attempts: int = int(os.getenv("MAX_ATTEMPTS", "3"))
    sandbox_timeout: int = int(os.getenv("SANDBOX_TIMEOUT_SECONDS", "600"))
    db_path: str = os.getenv("DB_PATH", "ci_doctor.db")


settings = Settings()
