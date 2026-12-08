"""Bounded HTTP diagnostics for the API Doctor endpoint."""

import asyncio
import ipaddress
import re
import socket
import time
import zlib
from typing import Any, Dict, Optional
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urlsplit, urlunsplit

import httpx

from app.schemas import DiagnosticRequest


ALLOWED_HOSTS = {"httpbin.org", "jsonplaceholder.typicode.com"}
REQUEST_TIMEOUT_SECONDS = 5.0
CONNECT_TIMEOUT_SECONDS = 2.0
TOTAL_DIAGNOSTIC_DEADLINE_SECONDS = 10.0
MAX_RESPONSE_BYTES = 10_000
_DECODE_CHUNK_BYTES = 8_192

_SENSITIVE_NAME = re.compile(
    r"(^|[-_])(authorization|cookie2?|auth(?:entication)?|tokens?|secrets?|"
    r"credentials?|passwords?|passphrase|api[-_]?keys?|access[-_]?keys?|"
    r"client[-_]?keys?|signatures?|sig|session(?:[-_]?id)?|key)([-_]|$)",
    re.IGNORECASE,
)
_SAFE_IDENTITY_HEADER = "Accept-Encoding"


class _UnsafeDestination(Exception):
    """Raised when DNS resolves an allowlisted hostname to a non-public IP."""


class _DNSResolutionError(Exception):
    """Raised when an allowlisted hostname cannot be resolved."""


class _InvalidEncodedResponse(Exception):
    """Raised for malformed or unsupported encoded response bodies."""


def _is_sensitive_name(name: str) -> bool:
    return bool(_SENSITIVE_NAME.search(name.replace(" ", "-")))


def _safe_report_url(url: str) -> str:
    """Redact URL credentials and values of credential-like query parameters."""
    parsed = urlsplit(url)
    hostname = parsed.hostname or ""
    if ":" in hostname:
        hostname = "[{}]".format(hostname)
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = hostname + (":{}".format(port) if port is not None else "")
    query = urlencode(
        [
            (key, "[REDACTED]" if _is_sensitive_name(key) else value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        ],
        safe="[]",
    )
    # Fragments are not sent to the server and can contain client-side tokens.
    return urlunsplit((parsed.scheme, netloc, parsed.path, query, ""))


def _sensitive_url_values(url: str):
    parsed = urlsplit(url)
    values = [value for value in (parsed.username, parsed.password) if value]
    values.extend(
        value
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if _is_sensitive_name(key) and value
    )
    encoded_values = []
    for value in values:
        encoded_values.extend((value, quote(value, safe=""), quote_plus(value, safe="")))
    return sorted(set(encoded_values), key=len, reverse=True)


def _redact_response_value(value: str, secrets):
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[REDACTED]")
    return value


def _safe_response_header_value(name: str, value: str, secrets) -> str:
    if name.lower() == "location":
        value = _safe_report_url(value)
    return _redact_response_value(value, secrets)


def _report(
    request: DiagnosticRequest,
    *,
    classification: str,
    message: str,
    status_code: Optional[int] = None,
    response_time_ms: Optional[float] = None,
    response_headers: Optional[Dict[str, str]] = None,
    response_body: Optional[str] = None,
    body_truncated: bool = False,
) -> Dict[str, Any]:
    return {
        "url": _safe_report_url(str(request.url)),
        "method": request.method,
        "status_code": status_code,
        "classification": classification,
        "response_time_ms": response_time_ms,
        "response_headers": response_headers or {},
        "response_body": response_body,
        "body_truncated": body_truncated,
        "diagnostic_message": message,
    }


def _is_public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_reserved
        and not ip.is_multicast
        and not ip.is_unspecified
    )


async def _resolve_and_validate_public_addresses(hostname: str, port: int) -> None:
    """Reject failed DNS and any answer that is not an ordinary public IP."""
    try:
        records = await _lookup_dns(hostname, port)
    except (socket.gaierror, OSError) as exc:
        raise _DNSResolutionError from exc
    addresses = {record[4][0] for record in records if record and len(record) > 4}
    if not addresses:
        raise _DNSResolutionError
    if any(not _is_public_address(address) for address in addresses):
        raise _UnsafeDestination


async def _lookup_dns(hostname: str, port: int):
    return await asyncio.get_running_loop().getaddrinfo(
        hostname,
        port,
        type=socket.SOCK_STREAM,
    )


def _safe_request_headers(headers: Optional[Dict[str, str]]) -> Dict[str, str]:
    safe_headers = {
        name: value
        for name, value in (headers or {}).items()
        if not _is_sensitive_name(name)
        and name.lower() not in {"host", "accept-encoding"}
    }
    # Ask for identity to avoid decompression unless a server ignores this preference.
    safe_headers[_SAFE_IDENTITY_HEADER] = "identity"
    return safe_headers


async def _iter_decoded_body(response: httpx.Response):
    """Yield bounded decoded chunks, supporting identity, gzip and deflate."""
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding in ("", "identity"):
        async for chunk in response.aiter_raw():
            yield chunk
        return
    if "," in encoding:
        raise _InvalidEncodedResponse("Stacked content encodings are unsupported")
    if encoding == "gzip":
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif encoding == "deflate":
        decoder = zlib.decompressobj(zlib.MAX_WBITS)
    else:
        raise _InvalidEncodedResponse("Unsupported content encoding")

    try:
        async for raw_chunk in response.aiter_raw():
            pending = raw_chunk
            while pending:
                previous_length = len(pending)
                decoded = decoder.decompress(pending, _DECODE_CHUNK_BYTES)
                pending = decoder.unconsumed_tail
                if decoded:
                    yield decoded
                if pending and len(pending) == previous_length and not decoded:
                    raise _InvalidEncodedResponse("Encoded response made no decoding progress")

        # Drain any output buffered by zlib in bounded chunks.
        while True:
            decoded = decoder.decompress(b"", _DECODE_CHUNK_BYTES)
            if not decoded:
                break
            yield decoded
        if not decoder.eof or decoder.unused_data:
            raise _InvalidEncodedResponse("Encoded response was incomplete or had trailing data")
    except zlib.error as exc:
        raise _InvalidEncodedResponse("Encoded response could not be decoded") from exc


async def _perform_diagnostic(
    request: DiagnosticRequest,
    started: float,
    state: Dict[str, Any],
) -> Dict[str, Any]:
    parsed_url = urlsplit(str(request.url))
    sensitive_values = _sensitive_url_values(str(request.url))
    try:
        port = parsed_url.port or 443
    except ValueError:
        return _report(
            request,
            classification="invalid_request",
            message="The request URL contains an invalid port.",
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    if (
        parsed_url.scheme != "https"
        or parsed_url.hostname not in ALLOWED_HOSTS
        or port != 443
        or parsed_url.username is not None
        or parsed_url.password is not None
    ):
        return _report(
            request,
            classification="destination_not_allowed",
            message="Only HTTPS URLs on the configured public test endpoint allowlist can be diagnosed.",
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    await _resolve_and_validate_public_addresses(parsed_url.hostname, port)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
        follow_redirects=False,
        verify=True,
        trust_env=False,
    ) as client:
        async with client.stream(
            "GET",
            str(request.url),
            headers=_safe_request_headers(request.headers),
        ) as response:
            state["status_code"] = response.status_code
            state["response_headers"] = {
                name: _safe_response_header_value(name, value, sensitive_values)
                for name, value in response.headers.items()
                if not _is_sensitive_name(name)
            }
            body = bytearray()
            truncated = False
            async for chunk in _iter_decoded_body(response):
                remaining = MAX_RESPONSE_BYTES - len(body)
                body.extend(chunk[:remaining])
                state["response_body"] = _redact_response_value(
                    bytes(body).decode("utf-8", errors="replace"),
                    sensitive_values,
                )
                if len(chunk) > remaining:
                    truncated = True
                    break

            body_text = _redact_response_value(
                bytes(body).decode("utf-8", errors="replace"),
                sensitive_values,
            )
            if response.status_code >= 400:
                classification = "http_error"
                message = (
                    "The server returned HTTP {}; the request reached the server, "
                    "but it reported an error.".format(response.status_code)
                )
            elif 300 <= response.status_code < 400:
                classification = "redirect"
                message = "The server returned HTTP {}; the redirect was not followed.".format(
                    response.status_code
                )
            else:
                classification = "success"
                message = "The server returned HTTP {}.".format(response.status_code)
            if truncated:
                message += " The decoded response body was limited to {} bytes.".format(
                    MAX_RESPONSE_BYTES
                )
            return _report(
                request,
                classification=classification,
                message=message,
                status_code=response.status_code,
                response_time_ms=round((time.perf_counter() - started) * 1000, 2),
                response_headers=state["response_headers"],
                response_body=body_text,
                body_truncated=truncated,
            )


async def diagnose(request: DiagnosticRequest) -> Dict[str, Any]:
    """Diagnose an allowlisted GET within a total DNS-plus-request deadline.

    ``response_time_ms`` measures elapsed time from before DNS resolution until
    body reading completes or stops at the size limit, or the request fails or
    reaches its deadline.
    """
    started = time.perf_counter()
    state: Dict[str, Any] = {"status_code": None, "response_headers": {}, "response_body": None}
    try:
        return await asyncio.wait_for(
            _perform_diagnostic(request, started, state),
            timeout=TOTAL_DIAGNOSTIC_DEADLINE_SECONDS,
        )
    except asyncio.TimeoutError:
        return _report(
            request,
            classification="timeout",
            message="The diagnostic exceeded its {:.1f} second total deadline.".format(
                TOTAL_DIAGNOSTIC_DEADLINE_SECONDS
            ),
            status_code=state["status_code"],
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
            response_headers=state["response_headers"],
            response_body=state["response_body"],
        )
    except _UnsafeDestination:
        return _report(
            request,
            classification="destination_not_allowed",
            message="The allowlisted hostname resolved to an address that is not publicly routable.",
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
        )
    except _DNSResolutionError:
        return _report(
            request,
            classification="dns_error",
            message="The allowlisted hostname could not be resolved.",
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
        )
    except httpx.TimeoutException:
        return _report(
            request,
            classification="timeout",
            message="The request exceeded an HTTP connection or read timeout.",
            status_code=state["status_code"],
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
            response_headers=state["response_headers"],
            response_body=state["response_body"],
        )
    except httpx.ConnectError:
        return _report(
            request,
            classification="connection_error",
            message="A connection to the test endpoint could not be established.",
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
        )
    except (_InvalidEncodedResponse, httpx.DecodingError, httpx.RemoteProtocolError):
        return _report(
            request,
            classification="invalid_response",
            message="The endpoint returned a malformed or unsupported HTTP response.",
            status_code=state["status_code"],
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
            response_headers=state["response_headers"],
            response_body=state["response_body"],
        )
    except (httpx.InvalidURL, httpx.UnsupportedProtocol, ValueError):
        return _report(
            request,
            classification="invalid_request",
            message="The request URL or headers could not be used to create a valid HTTP request.",
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
        )
    except httpx.RequestError:
        return _report(
            request,
            classification="network_error",
            message="A network error interrupted the request before a complete response was received.",
            status_code=state["status_code"],
            response_time_ms=round((time.perf_counter() - started) * 1000, 2),
            response_headers=state["response_headers"],
            response_body=state["response_body"],
        )
