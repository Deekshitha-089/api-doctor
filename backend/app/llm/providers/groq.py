"""Async Groq SDK adapter using model-specific structured JSON output."""

import asyncio
import json
import logging
import re
from typing import Any

import httpx

from app.config import LLMSettings
from app.llm.prompt import SYSTEM_INSTRUCTION
from app.llm.providers.base import ProviderError


logger = logging.getLogger(__name__)


class GroqProviderError(ProviderError):
    pass


GROQ_JSON_OUTPUT_INSTRUCTION = """Return exactly one valid JSON object and nothing outside it. Include all and only these fields: available, summary, likely_cause, evidence, recommended_actions, confidence, limitations.
Set available to the JSON boolean true. summary and likely_cause must be strings of at most 600 characters each.
Keep the analysis concise: use one short evidence string copied exactly from a value in the supplied diagnostic evidence, one recommended action, and one limitation. Each must be a one-item JSON array of strings. Do not paraphrase, normalize, or infer evidence; use no text from these instructions as evidence.
confidence must be a JSON number from 0 to 1 inclusive, not a string or percentage."""


def _provider_error_reason(error: Exception) -> str:
    error_name = type(error).__name__.lower()
    if isinstance(error, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)) or "timeout" in error_name:
        return "timeout"
    if isinstance(error, (httpx.RequestError, ConnectionError, OSError)) or "connectionerror" in error_name:
        return "network_error"

    status_code = getattr(error, "status_code", None)
    body = getattr(error, "body", None)
    message = getattr(error, "message", "")
    try:
        details = json.dumps(body, default=str).lower()
    except (TypeError, ValueError):
        details = str(body or "").lower()
    details += " " + str(message).lower()

    if any(marker in details for marker in ("quota", "resource_exhausted", "billing", "insufficient_quota")):
        return "quota_exhausted"
    if status_code in (401, 403):
        return "invalid_credentials"
    if status_code == 404:
        return "model_unavailable"
    if status_code == 429:
        return "rate_limited"
    if "authenticationerror" in error_name:
        return "invalid_credentials"
    if "ratelimiterror" in error_name:
        return "rate_limited"
    if "apiconnectionerror" in error_name:
        return "network_error"
    return "provider_error"


def _safe_error_response_field(error: Exception, field: str) -> str:
    body = getattr(error, "body", None)
    if not isinstance(body, dict):
        return "unavailable"
    provider_error = body.get("error")
    if not isinstance(provider_error, dict):
        return "unavailable"

    value = provider_error.get(field)
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return "unavailable"
    value = str(value)
    if len(value) > 96 or not re.fullmatch(r"[A-Za-z0-9_.\[\]-]{1,96}", value):
        return "unavailable"
    return value


def _log_safe_provider_error(error: Exception) -> None:
    status_code = getattr(error, "status_code", None)
    if isinstance(status_code, bool) or not isinstance(status_code, int) or not 100 <= status_code <= 599:
        status_code = "unavailable"

    logger.warning(
        "Groq provider exception: exception_class=%s http_status_code=%s "
        "provider_error_type=%s provider_error_code=%s provider_error_param=%s",
        type(error).__name__,
        status_code,
        _safe_error_response_field(error, "type"),
        _safe_error_response_field(error, "code"),
        _safe_error_response_field(error, "param"),
    )


def _create_client(settings: LLMSettings):
    # Import lazily so Gemini operation and provider selection tests need not
    # initialize or import the Groq SDK.
    from groq import AsyncGroq

    return AsyncGroq(
        api_key=settings.api_key,
        timeout=settings.timeout_seconds,
        max_retries=0,
    )


async def _close_client(client: Any) -> None:
    close = getattr(client, "close", None)
    if close is not None:
        try:
            result = close()
            if asyncio.iscoroutine(result):
                await result
        except Exception:
            # Closing errors must never replace provider results or diagnostics.
            pass


class GroqProvider:
    def __init__(self, settings: LLMSettings):
        self.settings = settings

    async def generate(self, prompt: str) -> str:
        if not self.settings.api_key:
            raise GroqProviderError("missing_configuration")

        client = None
        try:
            client = _create_client(self.settings)
            response = await asyncio.wait_for(
                client.chat.completions.create(
                    model=self.settings.model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                SYSTEM_INSTRUCTION
                                + "\n"
                                + GROQ_JSON_OUTPUT_INSTRUCTION
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                    include_reasoning=False,
                    reasoning_effort="low",
                    temperature=0.1,
                    max_completion_tokens=self.settings.max_output_tokens,
                    n=1,
                ),
                timeout=self.settings.timeout_seconds,
            )
            choices = getattr(response, "choices", None)
            if not choices:
                raise GroqProviderError("invalid_output")
            message = getattr(choices[0], "message", None)
            content = getattr(message, "content", None)
            if not isinstance(content, str):
                raise GroqProviderError("empty_response" if content is None else "invalid_output")
            if not content.strip():
                raise GroqProviderError("empty_response")
            return content
        except GroqProviderError:
            raise
        except Exception as error:
            _log_safe_provider_error(error)
            raise GroqProviderError(_provider_error_reason(error)) from None
        finally:
            if client is not None:
                await _close_client(client)
