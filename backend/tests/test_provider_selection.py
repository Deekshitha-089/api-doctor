import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.config import DEFAULT_GROQ_MODEL, LLMSettings, get_settings
from app.llm import service
from app.llm.providers import factory, groq
from app.llm.providers.base import ProviderError
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.groq import GroqProvider, GroqProviderError
from app.llm.schemas import AIAnalysis


BASE_REPORT = {
    "url": "https://jsonplaceholder.typicode.com/posts/1",
    "method": "GET",
    "status_code": 500,
    "classification": "http_error",
    "response_time_ms": 20.0,
    "response_headers": {"content-type": "application/json"},
    "response_body": "server failed",
    "body_truncated": False,
    "diagnostic_message": "The server returned HTTP 500.",
}


def output_json(**changes):
    output = {
        "available": True,
        "summary": "The endpoint returned HTTP 500.",
        "likely_cause": "The service may have encountered an internal error.",
        "evidence": ["500", "http_error"],
        "recommended_actions": ["Review the service logs."],
        "confidence": 0.7,
        "limitations": ["The response does not identify the server-side cause."],
    }
    output.update(changes)
    return json.dumps(output)


def test_configuration_defaults_to_gemini_and_reads_only_selected_key(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test-key")

    settings = get_settings()

    assert settings.provider == "gemini"
    assert settings.api_key == "gemini-test-key"
    assert settings.model == "gemini-3.8-flash"


def test_configuration_selects_groq_key_and_configurable_model(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test-key")
    monkeypatch.setenv("GROQ_MODEL", "custom-groq-model")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    settings = get_settings()

    assert settings.provider == "groq"
    assert settings.api_key == "groq-test-key"
    assert settings.model == "custom-groq-model"


def test_groq_does_not_require_or_use_gemini_credentials(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    settings = get_settings()

    assert settings.api_key is None
    with pytest.raises(ProviderError) as error:
        factory.create_provider(settings)
    assert error.value.reason == "missing_configuration"


def test_groq_configuration_defaults_to_documented_structured_model(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test-key")
    monkeypatch.delenv("GROQ_MODEL", raising=False)

    assert get_settings().model == DEFAULT_GROQ_MODEL
    assert DEFAULT_GROQ_MODEL == "openai/gpt-oss-20b"


def test_factory_selects_only_the_configured_provider():
    gemini_settings = LLMSettings(api_key="test-key", model="gemini-model")
    groq_settings = LLMSettings(api_key="test-key", model=DEFAULT_GROQ_MODEL, provider="groq")

    assert isinstance(factory.create_provider(gemini_settings), GeminiProvider)
    assert isinstance(factory.create_provider(groq_settings), GroqProvider)


@pytest.mark.parametrize(
    "provider,reason",
    [("gemini", "missing_configuration"), ("groq", "missing_configuration"), ("other", "unsupported_provider")],
)
def test_factory_rejects_missing_selected_credentials_and_unsupported_provider(provider, reason):
    with pytest.raises(ProviderError) as error:
        factory.create_provider(LLMSettings(api_key=None, model="", provider=provider))

    assert error.value.reason == reason
    assert "test-key" not in str(error.value)


class MockGroqClient:
    def __init__(self, response=None, error=None, delay=0):
        self.response = response
        self.error = error
        self.delay = delay
        self.calls = []
        self.closed = False
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create_completion)
        )

    async def create_completion(self, **kwargs):
        self.calls.append(kwargs)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.response

    async def close(self):
        self.closed = True


def groq_settings(**changes):
    values = {
        "api_key": "groq-test-key",
        "model": DEFAULT_GROQ_MODEL,
        "provider": "groq",
        "timeout_seconds": 0.5,
        "max_input_characters": 12_000,
        "max_input_tokens": 4_096,
        "max_output_tokens": 256,
    }
    values.update(changes)
    return LLMSettings(**values)


def test_groq_adapter_uses_plain_text_json_instruction_and_closes(monkeypatch):
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=output_json()))]
    )
    client = MockGroqClient(response=response)
    monkeypatch.setattr(groq, "_create_client", lambda settings: client)

    result = asyncio.run(GroqProvider(groq_settings()).generate('{"diagnostic_evidence_untrusted": {}}'))

    request = client.calls[0]
    assert result == output_json()
    assert request["model"] == DEFAULT_GROQ_MODEL
    assert "response_format" not in request
    system_instruction = request["messages"][0]["content"]
    assert "Return exactly one valid JSON object" in system_instruction
    assert "nothing outside it" in system_instruction
    for field in (
        "available",
        "summary",
        "likely_cause",
        "evidence",
        "recommended_actions",
        "confidence",
        "limitations",
    ):
        assert field in system_instruction
    assert "JSON boolean true" in system_instruction
    assert "one short evidence string copied exactly" in system_instruction
    assert "Do not paraphrase, normalize, or infer evidence" in system_instruction
    assert "one recommended action, and one limitation" in system_instruction
    assert "confidence must be a JSON number from 0 to 1" in system_instruction
    assert request["include_reasoning"] is False
    assert request["reasoning_effort"] == "low"
    assert request["max_completion_tokens"] == 256
    assert request["messages"][0]["role"] == "system"
    assert request["messages"][1]["role"] == "user"
    assert client.closed is True


@pytest.mark.parametrize(
    "response,expected_reason",
    [
        (SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="  "))]), "empty_response"),
        (SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content={"bad": "shape"}))]), "invalid_output"),
        (SimpleNamespace(choices=[]), "invalid_output"),
    ],
)
def test_groq_adapter_handles_malformed_empty_and_invalid_responses(monkeypatch, response, expected_reason):
    client = MockGroqClient(response=response)
    monkeypatch.setattr(groq, "_create_client", lambda settings: client)

    with pytest.raises(GroqProviderError) as error:
        asyncio.run(GroqProvider(groq_settings()).generate("prompt"))

    assert error.value.reason == expected_reason
    assert client.closed is True


class MockGroqAPIError(Exception):
    def __init__(self, status_code, body=None):
        super().__init__("safe mocked provider error")
        self.status_code = status_code
        self.body = body or {}
        self.message = "safe mocked provider error"


@pytest.mark.parametrize(
    "error,expected_reason",
    [
        (MockGroqAPIError(401), "invalid_credentials"),
        (MockGroqAPIError(403), "invalid_credentials"),
        (MockGroqAPIError(404), "model_unavailable"),
        (MockGroqAPIError(429), "rate_limited"),
        (MockGroqAPIError(429, {"error": {"message": "quota exhausted"}}), "quota_exhausted"),
        (MockGroqAPIError(402, {"error": {"message": "billing quota exhausted"}}), "quota_exhausted"),
        (httpx.ReadTimeout("safe timeout"), "timeout"),
        (httpx.ConnectError("safe connection failure"), "network_error"),
        (MockGroqAPIError(500), "provider_error"),
    ],
)
def test_groq_provider_maps_failures_without_exposing_details(monkeypatch, error, expected_reason):
    client = MockGroqClient(error=error)
    monkeypatch.setattr(groq, "_create_client", lambda settings: client)

    with pytest.raises(GroqProviderError) as raised:
        asyncio.run(GroqProvider(groq_settings()).generate("prompt"))

    assert raised.value.reason == expected_reason
    assert "groq-test-key" not in str(raised.value)
    assert client.closed is True


def test_groq_exception_log_contains_only_safe_metadata(monkeypatch, caplog):
    class BadRequestError(Exception):
        status_code = 400
        code = None
        message = "private provider detail"
        body = {
            "error": {
                "type": "invalid_request_error",
                "code": "invalid_json_schema",
                "param": "response_format.json_schema.schema.properties.confidence",
                "message": "sensitive response body",
            }
        }

    error = BadRequestError("Authorization: Bearer secret-request-value")
    client = MockGroqClient(error=error)
    monkeypatch.setattr(groq, "_create_client", lambda settings: client)

    with pytest.raises(GroqProviderError):
        asyncio.run(GroqProvider(groq_settings()).generate("sensitive prompt content"))

    assert "BadRequestError" in caplog.text
    assert "http_status_code=400" in caplog.text
    assert "provider_error_type=invalid_request_error" in caplog.text
    assert "provider_error_code=invalid_json_schema" in caplog.text
    assert "provider_error_param=response_format.json_schema.schema.properties.confidence" in caplog.text
    for sensitive_value in (
        "private provider detail",
        "sensitive response body",
        "secret-request-value",
        "sensitive prompt content",
    ):
        assert sensitive_value not in caplog.text


def test_groq_error_log_uses_unavailable_for_missing_or_unsafe_fields(monkeypatch, caplog):
    class BadRequestError(Exception):
        status_code = 400
        body = {"error": {"type": "invalid request", "code": None, "param": {"secret": "value"}}}

    client = MockGroqClient(error=BadRequestError("must not be logged"))
    monkeypatch.setattr(groq, "_create_client", lambda settings: client)

    with pytest.raises(GroqProviderError):
        asyncio.run(GroqProvider(groq_settings()).generate("private prompt"))

    assert "provider_error_type=unavailable" in caplog.text
    assert "provider_error_code=unavailable" in caplog.text
    assert "provider_error_param=unavailable" in caplog.text
    assert "must not be logged" not in caplog.text
    assert "private prompt" not in caplog.text


def test_groq_provider_enforces_timeout_and_closes_client(monkeypatch):
    client = MockGroqClient(delay=0.1)
    monkeypatch.setattr(groq, "_create_client", lambda settings: client)

    with pytest.raises(GroqProviderError) as error:
        asyncio.run(GroqProvider(groq_settings(timeout_seconds=0.01)).generate("prompt"))

    assert error.value.reason == "timeout"
    assert client.closed is True


@pytest.mark.parametrize(
    "raw_output,expected_reason",
    [
        ("not-json", "invalid_output"),
        ("```json\n" + output_json() + "\n```", "invalid_output"),
        ("Here is the result: " + output_json(), "invalid_output"),
        (output_json() + "\nThis is the result.", "invalid_output"),
        (output_json()[:-2], "invalid_output"),
        (output_json().replace('"summary":', '"overview":'), "invalid_output"),
        (output_json(confidence=3), "invalid_output"),
        (output_json(evidence=["not present in diagnostics"]), "invalid_output"),
    ],
)
def test_groq_service_rejects_malformed_invalid_or_ungrounded_output(monkeypatch, raw_output, expected_reason):
    settings = groq_settings()
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    provider = SimpleNamespace(generate=lambda prompt: None)

    async def generate(prompt):
        return raw_output

    provider.generate = generate
    monkeypatch.setattr(service, "create_provider", lambda selected: provider)

    result = asyncio.run(service.analyze_diagnostic(BASE_REPORT))

    assert result.available is False
    assert result.reason == expected_reason


def test_groq_pydantic_valid_but_ungrounded_evidence_is_rejected(monkeypatch):
    settings = groq_settings()
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    raw_output = output_json(evidence=["The database was unavailable."])
    AIAnalysis.model_validate_json(raw_output)

    class ProviderWithObservedOutput:
        async def generate(self, prompt):
            return raw_output

    monkeypatch.setattr(service, "create_provider", lambda selected: ProviderWithObservedOutput())
    result = asyncio.run(service.analyze_diagnostic(BASE_REPORT))

    assert result.available is False
    assert result.reason == "invalid_output"
    assert "evidence-grounding validation" in result.message


def test_groq_service_returns_successful_existing_analysis_schema(monkeypatch):
    settings = groq_settings()
    monkeypatch.setattr(service, "get_settings", lambda: settings)

    class SuccessfulGroqProvider:
        async def generate(self, prompt):
            return output_json()

    monkeypatch.setattr(service, "create_provider", lambda selected: SuccessfulGroqProvider())

    result = asyncio.run(service.analyze_diagnostic(BASE_REPORT))

    assert result.available is True
    assert result.evidence == ["500", "http_error"]


def test_unsupported_provider_is_unavailable_without_fallback(monkeypatch):
    settings = LLMSettings(api_key=None, model="", provider="unknown")
    monkeypatch.setattr(service, "get_settings", lambda: settings)

    result = asyncio.run(service.analyze_diagnostic(BASE_REPORT))

    assert result.available is False
    assert result.reason == "unsupported_provider"


def test_groq_provider_failure_does_not_switch_provider_or_break_diagnostic(monkeypatch):
    settings = groq_settings()
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    calls = []

    class FailingGroqProvider:
        async def generate(self, prompt):
            raise GroqProviderError("rate_limited")

    def selected_provider(selected_settings):
        calls.append(selected_settings.provider)
        return FailingGroqProvider()

    monkeypatch.setattr(service, "create_provider", selected_provider)

    result = asyncio.run(service.enrich_diagnostic_report(BASE_REPORT))

    assert calls == ["groq"]
    assert {key: result[key] for key in BASE_REPORT} == BASE_REPORT
    assert result["ai_analysis"]["reason"] == "rate_limited"
