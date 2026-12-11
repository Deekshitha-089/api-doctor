"""Provider-independent orchestration and graceful fallback for AI analysis."""

import json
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
    "invalid_output": "AI analysis is unavailable because the provider response was not valid supported JSON.",
    "input_too_large": "AI analysis is unavailable because diagnostic evidence exceeded the configured input limit.",
}


def unavailable_analysis(reason: str) -> AIAnalysisUnavailable:
    if reason not in _UNAVAILABLE_MESSAGES:
        reason = "provider_error"
    return AIAnalysisUnavailable(reason=reason, message=_UNAVAILABLE_MESSAGES[reason])


def _evidence_is_grounded(analysis: AIAnalysis, evidence_corpus: str) -> bool:
    return all(item in evidence_corpus for item in analysis.evidence)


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
        return unavailable_analysis("empty_response")
    try:
        analysis = AIAnalysis.model_validate_json(raw_output)
    except (ValueError, ValidationError, TypeError):
        return unavailable_analysis("invalid_output")
    analysis = _sanitize_analysis_output(analysis)
    if not _evidence_is_grounded(analysis, evidence_corpus):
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
