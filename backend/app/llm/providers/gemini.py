"""Google Gen AI SDK adapter. Provider-specific behavior stays isolated here."""

import asyncio
import json
from typing import Any, Dict

import httpx
from pydantic import BaseModel, Field

from app.config import LLMSettings
from app.llm.prompt import SYSTEM_INSTRUCTION
from app.llm.providers.base import ProviderError


class GeminiAIAnalysisSchema(BaseModel):
    """Provider schema without the boolean Literal unsupported by SDK conversion."""

    available: bool = Field(description="Must be true for a successful analysis.")
    summary: str = Field(min_length=1, max_length=600)
    likely_cause: str = Field(min_length=1, max_length=600)
    evidence: list[str] = Field(min_length=1, max_length=6)
    recommended_actions: list[str] = Field(min_length=1, max_length=6)
    confidence: float = Field(ge=0.0, le=1.0)
    limitations: list[str] = Field(min_length=1, max_length=6)


class GeminiProviderError(ProviderError):
    pass


def _provider_error_reason(error: Exception) -> str:
    if isinstance(error, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(error, (httpx.RequestError, ConnectionError, OSError)):
        return "network_error"

    code = getattr(error, "code", None)
    response_json = getattr(error, "response_json", None)
    safe_metadata = ""
    try:
        safe_metadata = json.dumps(response_json, default=str).lower()
    except (TypeError, ValueError):
        pass
    safe_message = str(getattr(error, "message", "")).lower()
    combined = safe_metadata + " " + safe_message

    if code in (401, 403) or "api_key_invalid" in combined or "api key not valid" in combined:
        return "invalid_credentials"
    if code == 404:
        return "model_unavailable"
    if code == 429:
        if any(marker in combined for marker in ("quota", "resource_exhausted", "daily limit")):
            return "quota_exhausted"
        return "rate_limited"
    return "provider_error"


def _create_client(settings: LLMSettings):
    # Import the SDK lazily so diagnostics and tests without AI configuration
    # remain available even if the optional provider package is absent.
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=settings.api_key,
        http_options=types.HttpOptions(
            timeout=int(settings.timeout_seconds * 1000),
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


async def _close_client(client: Any) -> None:
    async_client = getattr(client, "aio", None)
    close = getattr(async_client, "aclose", None)
    if close is not None:
        try:
            result = close()
            if asyncio.iscoroutine(result):
                await result
        except Exception:
            # Closing should not replace the analysis result or diagnostics.
            pass


class GeminiProvider:
    def __init__(self, settings: LLMSettings):
        self.settings = settings

    async def generate(self, prompt: str) -> str:
        if not self.settings.api_key:
            raise GeminiProviderError("missing_configuration")

        client = None
        try:
            client = _create_client(self.settings)
            config: Dict[str, Any] = {
                "system_instruction": (
                    SYSTEM_INSTRUCTION
                    + '\nFor a successful analysis, the required "available" field must be true.'
                ),
                "temperature": 0.1,
                "candidate_count": 1,
                "max_output_tokens": self.settings.max_output_tokens,
                "response_mime_type": "application/json",
                "response_schema": GeminiAIAnalysisSchema,
            }
            async def generate_with_token_bound():
                token_count = await asyncio.wait_for(
                    client.aio.models.count_tokens(
                        model=self.settings.model,
                        contents=[
                            SYSTEM_INSTRUCTION,
                            prompt,
                            json.dumps(
                                GeminiAIAnalysisSchema.model_json_schema(),
                                separators=(",", ":"),
                            ),
                        ],
                    ),
                    timeout=self.settings.timeout_seconds,
                )
                if getattr(token_count, "total_tokens", 0) > self.settings.max_input_tokens:
                    raise GeminiProviderError("input_too_large")
                return await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=self.settings.model,
                        contents=prompt,
                        config=config,
                    ),
                    timeout=self.settings.timeout_seconds,
                )

            response = await asyncio.wait_for(
                generate_with_token_bound(),
                timeout=(self.settings.timeout_seconds * 2) + 1,
            )
            text = getattr(response, "text", None)
            if not text:
                parsed = getattr(response, "parsed", None)
                if parsed is None:
                    raise GeminiProviderError("empty_response")
                if hasattr(parsed, "model_dump"):
                    parsed = parsed.model_dump()
                text = json.dumps(parsed, ensure_ascii=False)
            if not text.strip():
                raise GeminiProviderError("empty_response")
            return text
        except GeminiProviderError:
            raise
        except Exception as error:
            raise GeminiProviderError(_provider_error_reason(error)) from None
        finally:
            if client is not None:
                await _close_client(client)
