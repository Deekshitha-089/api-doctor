# API Doctor

API Doctor is a FastAPI service that diagnoses HTTP API responses and adds an optional LLM explanation through an explicitly selected Gemini or Groq provider. The HTTP diagnostic report remains the source of truth. AI analysis is an interpretation of sanitized evidence and is returned as unavailable when configuration or provider access fails.

AI, RAG, embeddings, and agent workflows are not implemented beyond this single diagnostic-analysis call.

## Problem statement

When an API call fails, developers need to distinguish an HTTP response such as 404 or 500 from a DNS, connection, or timeout failure. API Doctor collects the HTTP result and can ask the selected LLM provider to explain likely causes and next steps without replacing those observed facts.

## Features

- `GET /` welcome route and `GET /health` health check.
- `POST /diagnose` runs an allowlisted HTTPS GET and returns status, timing, response headers/body, and diagnostic classification.
- Gemini or Groq analysis fields: summary, likely cause, verbatim evidence excerpts, recommended actions, confidence, and limitations.
- If the selected provider is missing or fails, `/diagnose` still returns the original diagnostic report with `ai_analysis.available` set to `false`.
- Uses the official `google-genai` SDK asynchronously with structured JSON output.
- Uses the official Groq Python SDK asynchronously, with JSON Schema structured output on supported models.
- Bounds diagnostic evidence, checks input tokens, caps model output tokens, and makes no automatic retries.

## Architecture and request flow

1. FastAPI validates the request with Pydantic.
2. The HTTP diagnostic engine enforces the HTTPS hostname allowlist, DNS address checks, timeouts, response-size cap, and sensitive-data handling.
3. The LLM sanitizer selects only diagnostic fields, filters sensitive headers, redacts credential-like values, and truncates oversized body/header content.
4. A prompt sends the sanitized evidence as untrusted data, separate from the system instruction. The model has no tools and cannot execute actions.
5. The provider factory creates only the configured provider. Gemini counts input tokens before generation; Groq requests strict JSON Schema output only with models that support it.
6. Pydantic validates the response. Evidence entries must be verbatim excerpts from the sanitized diagnostic input. Invalid or failed analysis is marked unavailable while the HTTP report is preserved.

The `app.llm` package separates provider-independent prompt, sanitization, schema, and fallback logic from Gemini and Groq adapters. No provider is silently substituted. Groq does not expose the same token-count preflight, so it relies on the existing sanitized character bound and its configured output-token cap.

## Technology stack

- Python 3.10 or newer for both providers (the current official Groq Python SDK requires Python 3.10+)
- FastAPI, Pydantic, HTTPX, and Uvicorn
- Google Gen AI Python SDK (`google-genai`)
- `python-dotenv` for local configuration
- pytest and HTTPX `MockTransport` for offline tests

## Project structure

```text
api-doctor/
├── .env.example
├── .gitignore
├── README.md
└── backend/
    ├── app/
    │   ├── config.py
    │   ├── diagnostic_engine.py
    │   ├── llm/
    │   │   ├── prompt.py
    │   │   ├── sanitizer.py
    │   │   ├── schemas.py
    │   │   ├── service.py
    │   │   └── providers/
    │   │       ├── base.py
    │   │       ├── factory.py
    │   │       ├── gemini.py
    │   │       └── groq.py
    │   ├── main.py
    │   └── schemas.py
    ├── tests/
    │   ├── test_diagnostic_engine.py
    │   ├── test_llm_service.py
    │   └── test_provider_selection.py
    ├── requirements.txt
    └── requirements-dev.txt
```

## Installation and configuration

From the repository root, create and activate a virtual environment:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
```

On Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Install runtime and development dependencies:

```bash
python -m pip install -r requirements-dev.txt
```

Copy the root `.env.example` to `.env`, then set `LLM_PROVIDER` to `gemini` or `groq` and provide only the selected provider's API key. `.env` is ignored by Git. Gemini defaults to `gemini-3.8-flash`. Groq defaults to `openai/gpt-oss-20b`, which Groq currently lists as supporting strict structured outputs. If changing `GROQ_MODEL`, select a model listed for JSON Schema structured output; other models may reject this request. Model access depends on the key, account, and provider availability. Check the [Google Gen AI SDK documentation](https://googleapis.github.io/python-genai/), [Gemini model list](https://ai.google.dev/gemini-api/docs/models), [Groq SDK documentation](https://github.com/groq/groq-python), [Groq structured-output supported models](https://console.groq.com/docs/structured-outputs#supported-models), and [Groq model list](https://console.groq.com/docs/models) when upgrading.

## Run the backend

From `backend/` with the virtual environment active:

```bash
python -m uvicorn app.main:app --reload
```

Open [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs), then call `POST /diagnose`. The existing `/` and `/health` routes are unchanged.

To manually try each provider, configure its corresponding key and model in the root `.env`, then start the backend from `backend/` with one of these commands:

```bash
LLM_PROVIDER=gemini python -m uvicorn app.main:app --reload
LLM_PROVIDER=groq python -m uvicorn app.main:app --reload
```

These commands explicitly select one provider for that server process. Submit the same request from `/docs`; the service does not switch providers if the selected one fails.

Example request:

```json
{
  "url": "https://jsonplaceholder.typicode.com/posts/1",
  "method": "GET"
}
```

Example response shape (headers, timing, body, and analysis vary):

```json
{
  "url": "https://jsonplaceholder.typicode.com/posts/1",
  "method": "GET",
  "status_code": 200,
  "classification": "success",
  "response_time_ms": 42.7,
  "response_headers": {
    "content-type": "application/json; charset=utf-8"
  },
  "response_body": "{\"userId\":1,\"id\":1}",
  "body_truncated": false,
  "diagnostic_message": "The server returned HTTP 200.",
  "ai_analysis": {
    "available": true,
    "summary": "The endpoint returned a successful response.",
    "likely_cause": "No HTTP failure is indicated by this diagnostic.",
    "evidence": ["200", "success"],
    "recommended_actions": ["No corrective action is indicated by this response."],
    "confidence": 0.8,
    "limitations": ["This check does not validate application-specific business behavior."]
  }
}
```

If the selected provider cannot be used, the same response contains an unavailable result such as:

```json
{
  "ai_analysis": {
    "available": false,
    "reason": "missing_configuration",
    "message": "AI analysis is unavailable because the selected provider configuration is missing."
  }
}
```

## Run tests

From `backend/` with the development dependencies installed:

```bash
python -m pytest -q
```

All Gemini and Groq calls are mocked in automated tests. The suite does not require live provider keys, external websites, or live DNS.

## Configuration and limits

- `GEMINI_API_KEY`: required only when `LLM_PROVIDER=gemini`; read from the process environment or root `.env`.
- `GEMINI_MODEL`: optional model ID; defaults to `gemini-3.8-flash` and is never changed automatically if unavailable.
- `LLM_PROVIDER`: `gemini` (default) or `groq`; selection is explicit and there is no automatic fallback.
- `GROQ_API_KEY`: required only when `LLM_PROVIDER=groq`.
- `GROQ_MODEL`: optional Groq model; defaults to `openai/gpt-oss-20b`, a model listed for strict structured output.
- Provider request timeout: 12 seconds per provider operation.
- Input: sanitized diagnostic text is character-bounded; Gemini also checks against a 4,096-token budget using its token-count API. Groq has no equivalent preflight in this integration.
- Output: at most 512 generated tokens and one response choice, with low temperature and schema-constrained JSON.
- Retry policy: one attempt per provider request. Rate-limit and quota failures are returned without retrying, to avoid duplicate usage and cost.
- Gemini analysis makes a token-count request followed by generation; Groq makes one generation request. Provider failures may consume request quota.

Provider access and request limits vary by account and model and can change. Review the current [Gemini API pricing and free-tier terms](https://ai.google.dev/gemini-api/docs/pricing), [Gemini rate limits](https://ai.google.dev/gemini-api/docs/rate-limits), and [Groq rate limits](https://console.groq.com/docs/rate-limits). Review each provider's data handling terms before sending confidential diagnostics.

## Security and known limitations

- The HTTP diagnostic engine restricts destinations to HTTPS on its exact allowlisted public hosts, rejects non-public DNS answers, disables redirects and environment proxies, and preserves TLS verification.
- Sensitive request headers are not sent. Diagnostic response headers and body content are redacted before the selected provider receives them. URL query credentials and common token/key/password patterns are removed.
- Prompt-injection-like response content is untrusted evidence; it is not used as system instructions and no tools are available to the model.
- AI evidence entries must match verbatim text from the sanitized report. The model’s summary, likely cause, and recommendations remain generated hypotheses and may still be inaccurate; confidence and limitations are included to show uncertainty.
- DNS validation is a preflight check and does not pin the validated IP to the HTTP connection. DNS rebinding between validation and connection remains possible; see the diagnostic engine limitations above.
- A model can be unavailable or quota-restricted for a particular key even if the model is documented. In that case AI analysis is marked unavailable; the API does not switch providers.
- Groq strict JSON Schema output is supported only on a subset of models; configured models outside that list may return a provider error. The selected model is never replaced automatically.
- Supported decoded response encodings are identity, gzip, and deflate. Unsupported encodings are treated as invalid responses.

## Current status and roadmap

Phase 1 includes the HTTP diagnostic engine, Gemini and Groq explanations, structured validation, offline regression coverage, configuration, and documentation. Retrieval, embeddings, multi-step agents, and broader HTTP methods are not implemented.

Future phases may evaluate address-pinned DNS connections, richer model/provider selection, and retrieval features after their security and data-handling requirements are defined.
