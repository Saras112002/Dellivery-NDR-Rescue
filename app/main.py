"""FastAPI entry point. Run locally with: uvicorn app.main:app --reload"""
from fastapi import FastAPI

app = FastAPI(title="Dellivery NDR Rescue")


@app.get("/health")
def health():
    """Used by Render's health check and the external pinger that keeps the app awake."""
    return {"status": "ok"}
