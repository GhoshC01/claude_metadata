"""Health check."""

from __future__ import annotations

from fastapi import APIRouter

from config import get_settings
from schemas.response import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok",
        claude_configured=bool(settings.anthropic_api_key),
    )
