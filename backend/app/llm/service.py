"""Provider-independent orchestration and graceful fallback for AI analysis."""

import json
import logging
from typing import Any, Dict

from pydantic import ValidationError

from app.config import get_settings
from app.llm.prompt import SYSTEM_INSTRUCTION, build_diagnostic_prompt
from app.llm.providers.base import ProviderError
from app.llm.providers.factory import create_provider
from app.llm.sanitizer import redact_text, sanitize_diagnostic_evidence
from app.llm.schemas import AIAnalysis, AIAnalysisUnavailable, AnalysisResult


_UNAVAILABLE_MESSAGES = {
    "missing_configuration": "AI analysis is unavailable because the selected provider configuration is missing.",
    "unsupported_provider": "AI analysis is unavailable because the configured provider is not supported.",
    "invalid_credentials": "AI analysis is unavailable because the selected provider credentials were rejected.",
    "model_unavailable": "AI analysis is unavailable because the configured model is not available.",
    "rate_limited": "AI analysis is temporarily unavailable because the provider rate limit was reached.",
    "quota_exhausted": "AI analysis is unavailable because the provider quota is exhausted.",
    "timeout": "AI analysis did not finish before its timeout.",
    "network_error": "AI analysis is unavailable because the provider could not be reached.",
    "provider_error": "AI analysis is unavailable because the provider request failed.",
    "empty_response": "AI analysis is unavailable because the provider returned no content.",
    "invalid_output": "AI analysis is unavailable because the provider response failed JSON, schema, or evidence-grounding validation.",
    "input_too_large": "AI analysis is unavailable because diagnostic evidence exceeded the configured input limit.",
}

logger = logging.getLogger(__name__)


def unavailable_analysis(reason: str) -> AIAnalysisUnavailable:
    if reason not in _UNAVAILABLE_MESSAGES:
        reason = "provider_error"
    return AIAnalysisUnavailable(reason=reason, message=_UNAVAILABLE_MESSAGES[reason])


def _evidence_match_count(
    analysis: AIAnalysis,
    evidence_corpus: str,
    serialized_evidence: str,
) -> int:
    """Count evidence excerpts found verbatim in sanitized report values or JSON."""
    return sum(
        item in evidence_corpus or item in serialized_evidence
        for item in analysis.evidence
    )


def _log_validation_failure(
    stage: str,
    *,
    field_names=(),
    error_types=(),
    evidence_count=None,
    grounded_count=None,
) -> None:
    """Log validation metadata only; never include model output or report data."""
    logger.warning(
        "AI analysis rejected: validation_stage=%s field_names=%s error_types=%s "
        "evidence_count=%s grounded_count=%s",
        stage,
        ",".join(field_names) or "none",
        ",".join(error_types) or "none",
        evidence_count if evidence_count is not None else "unavailable",
        grounded_count if grounded_count is not None else "unavailable",
    )


def _validation_metadata(error: ValidationError):
    errors = error.errors(include_input=False)
    field_names = sorted(
        {
            ".".join(str(part) for part in item.get("loc", ())) or "root"
            for item in errors
        }
    )
    error_types = sorted({str(item.get("type", "unknown")) for item in errors})
    return field_names, error_types


def _sanitize_analysis_output(analysis: AIAnalysis) -> AIAnalysis:
    data = analysis.model_dump()
    limits = {
        "summary": 600,
        "likely_cause": 600,
        "evidence": 250,
        "recommended_actions": 300,
        "limitations": 250,
    }
    for field, limit in limits.items():
        value = data[field]
        if isinstance(value, list):
            data[field] = [redact_text(str(item))[:limit] for item in value]
        else:
            data[field] = redact_text(str(value))[:limit]
    return AIAnalysis.model_validate(data)


async def analyze_diagnostic(report: Dict[str, Any]) -> AnalysisResult:
    settings = get_settings()
    try:
        provider = create_provider(settings)
    except ProviderError as error:
        return unavailable_analysis(error.reason)

    evidence_budget = max(
        256,
        settings.max_input_characters - len(SYSTEM_INSTRUCTION) - 256,
    )
    evidence, evidence_corpus = sanitize_diagnostic_evidence(
        report,
        evidence_budget,
    )
    prompt = build_diagnostic_prompt(evidence)
    if len(prompt) + len(SYSTEM_INSTRUCTION) > settings.max_input_characters:
        return unavailable_analysis("input_too_large")

    try:
        raw_output = await provider.generate(prompt)
    except ProviderError as error:
        return unavailable_analysis(error.reason)
    except Exception:
        # Do not expose exception text: SDK messages can contain request data.
        return unavailable_analysis("provider_error")

    if not raw_output or not raw_output.strip():
        _log_validation_failure("empty_response")
        return unavailable_analysis("empty_response")
    try:
        analysis = AIAnalysis.model_validate_json(raw_output)
    except ValidationError as error:
        field_names, error_types = _validation_metadata(error)
        stage = "json_parse" if "json_invalid" in error_types else "pydantic_schema"
        _log_validation_failure(
            stage,
            field_names=field_names,
            error_types=error_types,
        )
        return unavailable_analysis("invalid_output")
    except (ValueError, TypeError):
        _log_validation_failure("json_parse")
        return unavailable_analysis("invalid_output")
    try:
        analysis = _sanitize_analysis_output(analysis)
    except ValidationError as error:
        field_names, error_types = _validation_metadata(error)
        _log_validation_failure(
            "output_sanitization",
            field_names=field_names,
            error_types=error_types,
        )
        return unavailable_analysis("invalid_output")
    serialized_evidence = json.dumps(
        evidence,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    grounded_count = _evidence_match_count(
        analysis,
        evidence_corpus,
        serialized_evidence,
    )
    if grounded_count != len(analysis.evidence):
        _log_validation_failure(
            "evidence_grounding",
            evidence_count=len(analysis.evidence),
            grounded_count=grounded_count,
        )
        return unavailable_analysis("invalid_output")
    return analysis


async def enrich_diagnostic_report(report: Dict[str, Any]) -> Dict[str, Any]:
    """Attach AI output without allowing any LLM error to replace diagnostics."""
    try:
        analysis = await analyze_diagnostic(report)
    except Exception:
        analysis = unavailable_analysis("provider_error")
    if not isinstance(analysis, (AIAnalysis, AIAnalysisUnavailable)):
        analysis = unavailable_analysis("invalid_output")
    return dict(report, ai_analysis=analysis.model_dump())
