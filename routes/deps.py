"""Shared FastAPI dependencies."""

from __future__ import annotations

from fastapi import Header, HTTPException, Request, status

from config import get_settings


async def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    settings = get_settings()
    expected = (settings.api_key or "").strip()
    if not expected:
        # Auth disabled when API_KEY is empty (local/dev convenience)
        return
    provided = x_api_key or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not provided or provided != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )


def get_processor(request: Request):
    processor = getattr(request.app.state, "processor", None)
    if processor is None:
        raise HTTPException(status_code=503, detail="Processor not ready")
    return processor
