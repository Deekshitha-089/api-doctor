from typing import Dict, Literal, Optional, Union

from pydantic import BaseModel, Field, HttpUrl

from app.llm.schemas import AIAnalysis, AIAnalysisUnavailable


class DiagnosticRequest(BaseModel):
    url: HttpUrl
    method: Literal["GET"] = "GET"
    headers: Optional[Dict[str, str]] = None


class DiagnosticReport(BaseModel):
    url: str
    method: Literal["GET"]
    status_code: Optional[int]
    classification: str
    response_time_ms: Optional[float] = Field(
        description=(
            "Elapsed milliseconds from before DNS lookup through body completion, "
            "size-limit stop, failure, or deadline."
        )
    )
    response_headers: Dict[str, str]
    response_body: Optional[str]
    body_truncated: bool
    diagnostic_message: str


class DiagnosisResponse(DiagnosticReport):
    ai_analysis: Union[AIAnalysis, AIAnalysisUnavailable] = Field(discriminator="available")
