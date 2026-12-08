# API Doctor

API Doctor is a small FastAPI service for checking and diagnosing HTTP API responses. It currently performs bounded GET requests against a short allowlist of public test services and returns a structured report. The project does not yet include AI, RAG, or agent functionality.

## Problem statement

When an API call fails, developers need to distinguish an HTTP response such as 404 or 500 from a connection, DNS, or timeout failure. API Doctor gathers the status, timing, response headers, and a safely limited response body in one report.

## Key features

- `GET /` welcome route and `GET /health` health check.
- `POST /diagnose` accepts a URL, GET method, and optional request headers.
- Classifies HTTP error statuses separately from DNS, connection, timeout, invalid-response, and rejected-destination results.
- Uses asynchronous HTTPX requests with connection/read timeouts and a 10 second overall deadline.
- Reads response bodies as a stream and caps decoded output at 10,000 bytes.
- Redacts common credential headers and credential-like URL query values from reports.
- Limits requests to HTTPS on exact allowlisted hosts: `httpbin.org` and `jsonplaceholder.typicode.com`.
- Includes automated tests using HTTPX `MockTransport`; tests make no requests to public websites.

## Architecture and request flow

1. FastAPI validates the request with the Pydantic `DiagnosticRequest` schema.
2. The diagnostic engine checks HTTPS, the exact hostname allowlist, port, and URL credentials.
3. It resolves the hostname and rejects the request if any returned address is not public.
4. It sends a GET through `httpx.AsyncClient` with TLS verification enabled, environment proxies disabled, and redirects disabled.
5. It streams identity, gzip, or deflate response content, stopping once the decoded body limit is exceeded.
6. It returns a `DiagnosticReport`; `response_time_ms` measures elapsed time from before DNS lookup until body reading completes or stops at the size limit, the request fails, or the total deadline expires.

## Technology stack

- Python 3.9 or newer
- FastAPI and Pydantic
- HTTPX
- Uvicorn
- pytest for automated tests

## Project structure

```text
api-doctor/
├── README.md
├── .gitignore
└── backend/
    ├── app/
    │   ├── __init__.py
    │   ├── diagnostic_engine.py
    │   ├── main.py
    │   └── schemas.py
    ├── tests/
    │   └── test_diagnostic_engine.py
    ├── requirements.txt
    └── requirements-dev.txt
```

## Installation and virtual environment

From the repository root, create and activate a virtual environment:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
```

On Windows PowerShell, activate it with:

```powershell
.venv\Scripts\Activate.ps1
```

Install runtime and development dependencies:

```bash
python -m pip install -r requirements-dev.txt
```

## Run the FastAPI backend

Run from the `backend/` directory with the virtual environment active:

```bash
python -m uvicorn app.main:app --reload
```

Open [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for the interactive Swagger documentation. The existing routes are available at `/` and `/health`; the diagnostic endpoint is `POST /diagnose`.

## Run automated tests

From `backend/` with the virtual environment active:

```bash
python -m pytest -q
```

Tests use HTTPX `MockTransport` and controlled async response streams. They do not depend on external websites or live DNS.

## Example diagnostic request

```bash
curl -X POST http://127.0.0.1:8000/diagnose \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://jsonplaceholder.typicode.com/posts/1","method":"GET"}'
```

Example response shape (timing, headers, and body vary):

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
  "diagnostic_message": "The server returned HTTP 200."
}
```

## Security protections and known limitations

- The engine only permits HTTPS on the exact hostnames `httpbin.org` and `jsonplaceholder.typicode.com`, on the default HTTPS port. It rejects URL credentials and does not follow redirects.
- It resolves the allowlisted hostname before requesting it and rejects loopback, private, link-local, reserved, multicast, unspecified, and other non-global IP addresses. Every DNS answer must pass.
- **DNS rebinding is not fully prevented.** HTTPX performs its own hostname lookup when opening the connection, after the validation lookup. The checked IP is not pinned to the socket, so a DNS change between the check and connection could bypass the address check. Stronger protection requires a transport that pins the validated address while preserving TLS hostname verification, or an outbound network policy that blocks private and special-use ranges.
- Requests do not use environment-configured proxies and redirects are disabled.
- Redirect responses are reported as `redirect`; their destination is never requested, and credential-like values in a reported `Location` header are redacted.
- Credential-like request headers are removed before sending. Sensitive response header names are omitted, URL credentials and credential-like query values are redacted, and those query values are also redacted if echoed in response headers or bodies. No request-header values are added to diagnostic reports.
- Response content is streamed and capped at 10,000 decoded bytes. Identity, gzip, and deflate encodings are supported; unsupported or stacked encodings are reported as invalid responses. A 10 second total deadline wraps DNS lookup, connection, and body reading; 2 second connect and 5 second HTTP operation timeouts also apply.
- Timing includes DNS lookup and body processing up to completion or the size-limit stop, so it is an end-to-end diagnostic duration rather than time-to-first-byte.
- The body limit bounds decoded chunks before they are accumulated in the report. The HTTP, TLS, and decompression libraries still hold transient buffers for individual network/decompression chunks.

## Current status and roadmap

Day 2 provides the first diagnostic engine, structured API report, security controls, and automated regression coverage. The service is currently rule-based and sends only GET requests to its configured test allowlist.

Possible future work:

- Add an address-pinned transport or network egress policy to close the DNS validation time-of-check/time-of-use gap.
- Add configurable, reviewed endpoint allowlists and broaden HTTP method support safely.
- Add richer diagnosis explanations and, later, optional AI or retrieval features. None of those AI, RAG, or agent features are implemented today.
