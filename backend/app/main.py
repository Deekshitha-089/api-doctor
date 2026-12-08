
from fastapi import FastAPI

from app.diagnostic_engine import diagnose
from app.schemas import DiagnosticReport, DiagnosticRequest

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


@app.post("/diagnose", response_model=DiagnosticReport)
async def diagnose_api(request: DiagnosticRequest):
    return await diagnose(request)
