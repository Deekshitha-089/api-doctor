"""Central application configuration loaded from the environment and root .env."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env", override=False)

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
GEMINI_TIMEOUT_SECONDS = 12.0
GEMINI_MAX_INPUT_CHARACTERS = 12_000
GEMINI_MAX_INPUT_TOKENS = 4_096
GEMINI_MAX_OUTPUT_TOKENS = 512


@dataclass(frozen=True)
class LLMSettings:
    api_key: Optional[str]
    model: str
    provider: str = "gemini"
    timeout_seconds: float = GEMINI_TIMEOUT_SECONDS
    max_input_characters: int = GEMINI_MAX_INPUT_CHARACTERS
    max_input_tokens: int = GEMINI_MAX_INPUT_TOKENS
    max_output_tokens: int = GEMINI_MAX_OUTPUT_TOKENS


def get_settings() -> LLMSettings:
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    if provider == "gemini":
        api_key = os.getenv("GEMINI_API_KEY", "").strip() or None
        model = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
    elif provider == "groq":
        api_key = os.getenv("GROQ_API_KEY", "").strip() or None
        model = os.getenv("GROQ_MODEL", "").strip() or DEFAULT_GROQ_MODEL
    else:
        api_key = None
        model = ""
    return LLMSettings(api_key=api_key, model=model, provider=provider)
