from typing import List, Literal, Union

from pydantic import BaseModel, Field


class AIAnalysis(BaseModel):
    available: Literal[True] = True
    summary: str = Field(min_length=1, max_length=600)
    likely_cause: str = Field(min_length=1, max_length=600)
    evidence: List[str] = Field(min_length=1, max_length=6)
    recommended_actions: List[str] = Field(min_length=1, max_length=6)
    confidence: float = Field(ge=0.0, le=1.0)
    limitations: List[str] = Field(min_length=1, max_length=6)


class AIAnalysisUnavailable(BaseModel):
    available: Literal[False] = False
    reason: Literal[
        "missing_configuration",
        "unsupported_provider",
        "invalid_credentials",
        "model_unavailable",
        "rate_limited",
        "quota_exhausted",
        "timeout",
        "network_error",
        "provider_error",
        "empty_response",
        "invalid_output",
        "input_too_large",
    ]
    message: str


AnalysisResult = Union[AIAnalysis, AIAnalysisUnavailable]
