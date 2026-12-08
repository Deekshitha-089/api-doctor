
from fastapi import FastAPI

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
