
from fastapi import FastAPI

from app.diagnostic_engine import diagnose
from app.llm.service import enrich_diagnostic_report
from app.schemas import DiagnosisResponse, DiagnosticRequest

app = FastAPI(
    title="API Doctor",
    description="An AI-powered API debugging assistant",
    version="0.1.0"
)


@app.get("/")
def home():
    return {
        "message": "Welcome to API Doctor!",
        "status": "running"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }


@app.post("/diagnose", response_model=DiagnosisResponse)
async def diagnose_api(request: DiagnosticRequest):
    diagnostic_report = await diagnose(request)
    return await enrich_diagnostic_report(diagnostic_report)
