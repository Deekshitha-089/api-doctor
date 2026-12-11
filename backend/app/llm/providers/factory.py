"""Explicitly select the configured LLM provider; never switch implicitly."""

from app.config import LLMSettings
from app.llm.providers.base import LLMProvider, ProviderError
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.groq import GroqProvider


def create_provider(settings: LLMSettings) -> LLMProvider:
    if settings.provider == "gemini":
        provider = GeminiProvider
    elif settings.provider == "groq":
        provider = GroqProvider
    else:
        raise ProviderError("unsupported_provider")

    if not settings.api_key:
        raise ProviderError("missing_configuration")
    return provider(settings)
