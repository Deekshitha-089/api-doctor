"""Minimize and redact diagnostic data before it is sent to an LLM provider."""

import json
import re
from typing import Any, Dict, Tuple


MAX_RESPONSE_BODY_CHARACTERS = 6_000
MAX_RESPONSE_HEADERS = 16
MAX_HEADER_VALUE_CHARACTERS = 300

_SENSITIVE_HEADER = re.compile(
    r"(^|[-_])(authorization|cookie2?|auth(?:entication)?|tokens?|secrets?|"
    r"credentials?|passwords?|passphrase|api[-_]?keys?|access[-_]?keys?|"
    r"client[-_]?keys?|signatures?|sig|session(?:[-_]?id)?|key)([-_]|$)",
    re.IGNORECASE,
)
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)([\"']?(?:authorization|proxy-authorization|cookie2?|set-cookie2?|"
    r"api[-_]?key|access[-_]?key|client[-_]?key|auth(?:entication)?|"
    r"token|secret|credential|password|passphrase|signature|session[-_]?id)"
    r"[\"']?\s*[:=]\s*[\"']?)([^\"'\s,;&}]+)"
)
_BEARER_VALUE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_GOOGLE_API_KEY = re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")


def _is_sensitive_header(name: str) -> bool:
    return bool(_SENSITIVE_HEADER.search(name.replace(" ", "-")))


def redact_text(value: str) -> str:
    value = _SENSITIVE_ASSIGNMENT.sub(r"\1[REDACTED]", value)
    value = _BEARER_VALUE.sub(r"\1 [REDACTED]", value)
    return _GOOGLE_API_KEY.sub("[REDACTED]", value)


def sanitize_diagnostic_evidence(
    report: Dict[str, Any],
    max_characters: int,
) -> Tuple[Dict[str, Any], str]:
    headers = {}
    for name, value in (report.get("response_headers") or {}).items():
        if _is_sensitive_header(str(name)):
            continue
        if len(headers) >= MAX_RESPONSE_HEADERS:
            break
        headers[str(name)[:100]] = redact_text(str(value)[:MAX_HEADER_VALUE_CHARACTERS])

    body = redact_text(str(report.get("response_body") or ""))
    body_was_truncated = bool(report.get("body_truncated"))
    if len(body) > MAX_RESPONSE_BODY_CHARACTERS:
        body = body[:MAX_RESPONSE_BODY_CHARACTERS]
        body_was_truncated = True

    evidence = {
        "url": redact_text(str(report.get("url") or ""))[:1_000],
        "method": str(report.get("method") or "")[:16],
        "status_code": report.get("status_code"),
        "classification": str(report.get("classification") or "")[:80],
        "response_time_ms": report.get("response_time_ms"),
        "response_headers": headers,
        "response_body": body,
        "body_truncated": body_was_truncated,
        "diagnostic_message": redact_text(str(report.get("diagnostic_message") or ""))[:600],
    }

    serialized = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
    while len(serialized) > max_characters and evidence["response_body"]:
        excess = len(serialized) - max_characters
        current_body = evidence["response_body"]
        remove_count = min(len(current_body), max(excess, 1) + 32)
        evidence["response_body"] = current_body[:-remove_count]
        evidence["body_truncated"] = True
        serialized = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))

    while len(serialized) > max_characters and evidence["response_headers"]:
        evidence["response_headers"].pop(next(reversed(evidence["response_headers"])))
        serialized = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))

    if len(serialized) > max_characters:
        # Remaining fields are fixed-size scalar metadata, but this guard keeps
        # future schema additions from accidentally exceeding the provider limit.
        evidence = {
            "status_code": evidence["status_code"],
            "classification": evidence["classification"],
            "response_body": "",
            "response_headers": {},
            "body_truncated": True,
        }
        serialized = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))

    corpus = "\n".join(
        str(value)
        for value in (
            evidence.get("url", ""),
            evidence.get("method", ""),
            evidence.get("status_code", ""),
            evidence.get("classification", ""),
            evidence.get("response_time_ms", ""),
            evidence.get("diagnostic_message", ""),
            *["{}: {}".format(key, value) for key, value in evidence["response_headers"].items()],
            evidence.get("response_body", ""),
        )
    )
    return evidence, corpus
