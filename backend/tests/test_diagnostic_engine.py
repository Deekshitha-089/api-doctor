import asyncio
import gzip
import socket
import time

import httpx
import pytest
from pydantic import ValidationError

from app import diagnostic_engine
from app.diagnostic_engine import MAX_RESPONSE_BYTES, diagnose
from app.schemas import DiagnosticRequest


@pytest.fixture
def install_mock_transport(monkeypatch):
    """Use an in-memory HTTPX transport and skip real DNS for HTTP tests."""
    real_client = httpx.AsyncClient

    async def allow_test_hostname(hostname, port):
        return None

    monkeypatch.setattr(
        diagnostic_engine,
        "_resolve_and_validate_public_addresses",
        allow_test_hostname,
    )

    def install(handler):
        transport = httpx.MockTransport(handler)

        def client_with_mock_transport(*args, **kwargs):
            kwargs["transport"] = transport
            return real_client(*args, **kwargs)

        monkeypatch.setattr(diagnostic_engine.httpx, "AsyncClient", client_with_mock_transport)

    return install


def make_request(url="https://jsonplaceholder.typicode.com/posts/1", **kwargs):
    return DiagnosticRequest(url=url, **kwargs)


def run_diagnostic(request):
    return asyncio.run(diagnose(request))


class DelayedAsyncBody(httpx.AsyncByteStream):
    def __init__(self, chunks, delay=0.0, repeat=False):
        self.chunks = chunks
        self.delay = delay
        self.repeat = repeat
        self.closed = False
        self.emitted = 0

    async def __aiter__(self):
        if self.repeat:
            while True:
                await asyncio.sleep(self.delay)
                self.emitted += 1
                yield self.chunks[0]
        else:
            for chunk in self.chunks:
                await asyncio.sleep(self.delay)
                self.emitted += 1
                yield chunk

    async def aclose(self):
        self.closed = True


def mock_response(status_code, body=b"", headers=None):
    return httpx.Response(
        status_code,
        headers=headers,
        stream=DelayedAsyncBody([body]),
    )


def test_successful_response(install_mock_transport):
    install_mock_transport(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "application/json", "x-test": "present"},
            stream=DelayedAsyncBody([b'{"id":1}']),
        )
    )

    report = run_diagnostic(make_request())

    assert report["status_code"] == 200
    assert report["classification"] == "success"
    assert report["response_body"] == '{"id":1}'
    assert report["response_headers"]["x-test"] == "present"
    assert report["response_time_ms"] >= 0
    assert report["body_truncated"] is False


@pytest.mark.parametrize("status_code", [404, 500, 401, 403, 429, 502])
def test_http_error_responses_are_distinct_from_network_errors(
    install_mock_transport,
    status_code,
):
    install_mock_transport(
        lambda request: mock_response(status_code, b"server error")
    )

    report = run_diagnostic(make_request())

    assert report["status_code"] == status_code
    assert report["classification"] == "http_error"
    assert "HTTP {}".format(status_code) in report["diagnostic_message"]


def test_redirect_is_reported_and_not_followed_or_leaked(install_mock_transport):
    observed_urls = []

    def handler(request):
        observed_urls.append(str(request.url))
        return mock_response(
            302,
            headers={"location": "https://example.com/?access_token=redirect-secret"},
        )

    install_mock_transport(handler)

    report = run_diagnostic(make_request())

    assert report["classification"] == "redirect"
    assert report["status_code"] == 302
    assert observed_urls == ["https://jsonplaceholder.typicode.com/posts/1"]
    assert "example.com" in report["response_headers"]["location"]
    assert "[REDACTED]" in report["response_headers"]["location"]
    assert "redirect-secret" not in repr(report)


def test_http_timeout_exception_is_classified_as_timeout(install_mock_transport):
    def timeout_handler(request):
        raise httpx.ReadTimeout("simulated timeout", request=request)

    install_mock_transport(timeout_handler)

    report = run_diagnostic(make_request())

    assert report["classification"] == "timeout"
    assert report["status_code"] is None
    assert report["response_time_ms"] is not None


def test_connection_exception_is_classified_separately(install_mock_transport):
    def connection_error_handler(request):
        raise httpx.ConnectError("simulated connection failure", request=request)

    install_mock_transport(connection_error_handler)

    report = run_diagnostic(make_request())

    assert report["classification"] == "connection_error"
    assert report["status_code"] is None
    assert report["response_time_ms"] is not None


def test_decoded_gzip_response_is_truncated_to_byte_limit(install_mock_transport):
    response_body = b"x" * (MAX_RESPONSE_BYTES + 123)
    compressed_body = gzip.compress(response_body)
    install_mock_transport(
        lambda request: httpx.Response(
            200,
            headers={"content-encoding": "gzip"},
            stream=DelayedAsyncBody([compressed_body]),
        )
    )

    report = run_diagnostic(make_request())

    assert report["classification"] == "success"
    assert len(report["response_body"].encode("utf-8")) == MAX_RESPONSE_BYTES
    assert report["body_truncated"] is True
    assert str(MAX_RESPONSE_BYTES) in report["diagnostic_message"]


def test_unsupported_content_encoding_is_classified_as_invalid_response(
    install_mock_transport,
):
    install_mock_transport(
        lambda request: httpx.Response(
            200,
            headers={"content-encoding": "br"},
            stream=DelayedAsyncBody([b"compressed data"]),
        )
    )

    report = run_diagnostic(make_request())

    assert report["classification"] == "invalid_response"
    assert report["status_code"] == 200
    assert report["response_body"] is None


def test_response_stream_is_closed_when_body_limit_is_reached(install_mock_transport):
    stream = DelayedAsyncBody([b"x" * (MAX_RESPONSE_BYTES + 1), b"must not be read"])
    install_mock_transport(
        lambda request: httpx.Response(200, stream=stream)
    )

    report = run_diagnostic(make_request())

    assert report["body_truncated"] is True
    assert stream.closed is True
    assert stream.emitted == 1


def test_total_deadline_interrupts_a_continuously_streaming_response(
    install_mock_transport,
    monkeypatch,
):
    stream = DelayedAsyncBody([b"x"], delay=0.02, repeat=True)
    install_mock_transport(lambda request: httpx.Response(200, stream=stream))
    monkeypatch.setattr(diagnostic_engine, "TOTAL_DIAGNOSTIC_DEADLINE_SECONDS", 0.08)
    started = time.perf_counter()

    report = run_diagnostic(make_request())

    elapsed = time.perf_counter() - started
    assert report["classification"] == "timeout"
    assert report["status_code"] == 200
    assert elapsed < 0.5
    assert stream.closed is True


def test_total_deadline_includes_dns_resolution(install_mock_transport, monkeypatch):
    async def never_resolve(hostname, port):
        await asyncio.Event().wait()

    monkeypatch.setattr(diagnostic_engine, "_resolve_and_validate_public_addresses", never_resolve)
    monkeypatch.setattr(diagnostic_engine, "TOTAL_DIAGNOSTIC_DEADLINE_SECONDS", 0.05)

    report = run_diagnostic(make_request())

    assert report["classification"] == "timeout"
    assert report["status_code"] is None
    assert report["response_time_ms"] >= 40


def test_response_time_includes_body_reading(install_mock_transport):
    stream = DelayedAsyncBody([b"first", b"second"], delay=0.06)
    install_mock_transport(lambda request: httpx.Response(200, stream=stream))
    started = time.perf_counter()

    report = run_diagnostic(make_request())

    wall_time_ms = (time.perf_counter() - started) * 1000
    assert report["classification"] == "success"
    assert report["response_body"] == "firstsecond"
    assert report["response_time_ms"] >= 100
    assert report["response_time_ms"] <= wall_time_ms + 10


def test_invalid_url_is_rejected_by_request_schema():
    with pytest.raises(ValidationError):
        DiagnosticRequest(url="not-a-valid-url")


@pytest.mark.parametrize(
    "url",
    [
        "http://jsonplaceholder.typicode.com/posts/1",
        "https://example.com/",
        "https://127.0.0.1/",
        "https://jsonplaceholder.typicode.com:8443/posts/1",
        "https://user:password@jsonplaceholder.typicode.com/posts/1",
    ],
)
def test_disallowed_url_is_blocked_before_http_client_creation(monkeypatch, url):
    def unexpected_client(*args, **kwargs):
        pytest.fail("HTTP client must not be created for a disallowed destination")

    monkeypatch.setattr(diagnostic_engine.httpx, "AsyncClient", unexpected_client)

    report = run_diagnostic(DiagnosticRequest(url=url))

    assert report["classification"] == "destination_not_allowed"
    assert report["status_code"] is None


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "::1",
        "10.1.2.3",
        "169.254.1.1",
        "192.0.2.1",
        "224.0.0.1",
        "0.0.0.0",
        "fc00::1",
        "fe80::1",
        "::",
    ],
)
def test_non_public_ip_addresses_are_rejected(address):
    assert diagnostic_engine._is_public_address(address) is False


def test_public_ip_address_is_accepted():
    assert diagnostic_engine._is_public_address("8.8.8.8") is True


def test_dns_answers_with_private_addresses_are_blocked(monkeypatch):
    async def private_dns_answer(hostname, port):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("127.0.0.1", port),
            )
        ]

    monkeypatch.setattr(diagnostic_engine, "_lookup_dns", private_dns_answer)

    with pytest.raises(diagnostic_engine._UnsafeDestination):
        asyncio.run(
            diagnostic_engine._resolve_and_validate_public_addresses(
                "jsonplaceholder.typicode.com",
                443,
            )
        )


def test_dns_resolution_failure_is_reported_without_http_request(monkeypatch):
    async def failed_dns_lookup(hostname, port):
        raise socket.gaierror("simulated DNS failure")

    def unexpected_client(*args, **kwargs):
        pytest.fail("HTTP client must not be created when DNS resolution fails")

    monkeypatch.setattr(diagnostic_engine, "_lookup_dns", failed_dns_lookup)
    monkeypatch.setattr(diagnostic_engine.httpx, "AsyncClient", unexpected_client)

    report = run_diagnostic(make_request())

    assert report["classification"] == "dns_error"
    assert report["status_code"] is None


def test_sensitive_headers_are_filtered_and_secret_values_not_reported(
    install_mock_transport,
):
    observed_headers = {}
    response_headers = {
        "set-cookie": "session=response-secret",
        "authorization": "Bearer response-secret",
        "x-api-key": "response-secret",
        "x-auth-token": "response-secret",
        "x-client-secret": "response-secret",
        "x-test": "visible",
    }

    def handler(request):
        observed_headers.update(request.headers)
        return mock_response(
            200,
            body=b"request echoed: query-secret",
            headers=dict(response_headers, **{"x-echo": "query-secret"}),
        )

    install_mock_transport(handler)
    secrets = ["request-secret-{}".format(index) for index in range(10)]
    request = make_request(
        url="https://jsonplaceholder.typicode.com/posts/1?api_key=query-secret&mode=test#fragment-secret",
        headers={
            "Authorization": "Bearer " + secrets[0],
            "Proxy-Authorization": "Basic " + secrets[1],
            "Cookie": secrets[2],
            "Set-Cookie": secrets[3],
            "X-API-Key": secrets[4],
            "X-Auth-Token": secrets[5],
            "X-Access-Token": secrets[6],
            "X-Client-Secret": secrets[7],
            "X-Credential": secrets[8],
            "X-Signature": secrets[9],
            "X-Password": "extra-password-secret",
            "Host": "attacker.example",
            "X-Test": "visible",
        },
    )

    report = run_diagnostic(request)
    report_text = repr(report)

    for header_name in (
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
        "x-access-token",
        "x-client-secret",
        "x-credential",
        "x-signature",
        "x-password",
    ):
        assert header_name not in observed_headers
        assert header_name not in report["response_headers"]
    for secret in secrets + [
        "extra-password-secret",
        "response-secret",
        "query-secret",
        "fragment-secret",
    ]:
        assert secret not in report_text
    assert "[REDACTED]" in report["url"]
    assert "mode=test" in report["url"]
    assert "fragment-secret" not in report["url"]
    assert observed_headers["host"] == "jsonplaceholder.typicode.com"
    assert observed_headers["accept-encoding"] == "identity"
    assert observed_headers["x-test"] == "visible"
    assert report["response_headers"]["x-test"] == "visible"
    assert report["response_body"] == "request echoed: [REDACTED]"
    assert report["response_headers"]["x-echo"] == "[REDACTED]"


def test_url_credentials_are_redacted_in_disallowed_destination_report():
    request = DiagnosticRequest(
        url="https://username:password-secret@example.com/?access_token=url-secret"
    )

    report = run_diagnostic(request)

    assert report["classification"] == "destination_not_allowed"
    assert "username" not in report["url"]
    assert "password-secret" not in repr(report)
    assert "url-secret" not in repr(report)
