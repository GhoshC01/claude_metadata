"""Anthropic Claude client — OCR vision + text analysis with retries."""

from __future__ import annotations

import asyncio
import base64
import json
import random
import re
from dataclasses import dataclass
from typing import Any, Optional

import anthropic
from anthropic import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    RateLimitError,
)

from config import Settings, get_settings


class ClaudeError(Exception):
    pass


class ClaudeAuthError(ClaudeError):
    pass


class ClaudeBadRequestError(ClaudeError):
    pass


@dataclass
class ClaudeResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: Optional[str] = None
    truncated: bool = False
    model: str = ""

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ClaudeService:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self._client: Optional[anthropic.AsyncAnthropic] = None
        self._page_sem = asyncio.Semaphore(self.settings.max_concurrent_pages)

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        if self._client is None:
            if not self.settings.anthropic_api_key:
                raise ClaudeAuthError("ANTHROPIC_API_KEY is not configured")
            self._client = anthropic.AsyncAnthropic(
                api_key=self.settings.anthropic_api_key,
                timeout=float(self.settings.api_timeout),
                max_retries=0,
            )
        return self._client

    def estimate_cost(self, input_tokens: int, output_tokens: int) -> float:
        inp = (input_tokens / 1_000_000) * self.settings.price_input_per_mtok
        out = (output_tokens / 1_000_000) * self.settings.price_output_per_mtok
        return round(inp + out, 8)

    def _should_retry(self, exc: Exception) -> bool:
        if isinstance(exc, (RateLimitError, APITimeoutError, APIConnectionError)):
            return True
        if isinstance(exc, APIStatusError):
            return getattr(exc, "status_code", None) in {408, 409, 429, 500, 502, 503, 504}
        return False

    def _reraise(self, exc: Exception) -> None:
        if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
            raise ClaudeAuthError(str(exc)) from exc
        if isinstance(
            exc,
            (
                anthropic.BadRequestError,
                anthropic.NotFoundError,
                anthropic.UnprocessableEntityError,
            ),
        ):
            raise ClaudeBadRequestError(str(exc)) from exc
        raise ClaudeError(str(exc)) from exc

    async def _create(
        self,
        *,
        messages: list[dict[str, Any]],
        system: str,
        max_tokens: int,
    ) -> ClaudeResult:
        last: Optional[Exception] = None
        for attempt in range(self.settings.max_retries + 1):
            try:
                # Anthropic SDK 2.x Messages.create no longer accepts temperature
                msg = await self.client.messages.create(
                    model=self.settings.claude_model,
                    max_tokens=max_tokens,
                    system=system,
                    messages=messages,
                )
                parts = [
                    getattr(b, "text", "")
                    for b in (msg.content or [])
                    if getattr(b, "type", None) == "text"
                ]
                usage = getattr(msg, "usage", None)
                stop = getattr(msg, "stop_reason", None)
                return ClaudeResult(
                    text="\n".join(parts).strip(),
                    input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                    output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
                    stop_reason=stop,
                    truncated=(stop == "max_tokens"),
                    model=getattr(msg, "model", self.settings.claude_model) or self.settings.claude_model,
                )
            except Exception as exc:  # noqa: BLE001
                last = exc
                if isinstance(
                    exc,
                    (
                        anthropic.AuthenticationError,
                        anthropic.PermissionDeniedError,
                        anthropic.BadRequestError,
                        anthropic.NotFoundError,
                        anthropic.UnprocessableEntityError,
                    ),
                ):
                    self._reraise(exc)
                if attempt >= self.settings.max_retries or not self._should_retry(exc):
                    self._reraise(exc)
                delay = min(60.0, (2**attempt)) + random.uniform(0, 0.5)
                await asyncio.sleep(delay)
        raise ClaudeError(str(last) if last else "Claude request failed")

    async def ocr_page_image(
        self,
        *,
        image_bytes: bytes,
        media_type: str,
        system: str,
        user_text: str,
    ) -> ClaudeResult:
        async with self._page_sem:
            b64 = base64.standard_b64encode(image_bytes).decode("ascii")
            messages = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": b64,
                            },
                        },
                        {"type": "text", "text": user_text},
                    ],
                }
            ]
            return await self._create(
                messages=messages,
                system=system,
                max_tokens=self.settings.ocr_max_tokens,
            )

    async def analyze_text(
        self,
        *,
        system: str,
        user_text: str,
        max_tokens: Optional[int] = None,
    ) -> ClaudeResult:
        messages = [{"role": "user", "content": user_text}]
        return await self._create(
            messages=messages,
            system=system,
            max_tokens=max_tokens or self.settings.metadata_max_tokens,
        )

    async def analyze_with_images(
        self,
        *,
        system: str,
        user_text: str,
        images: list[tuple[bytes, str]],
        max_tokens: Optional[int] = None,
    ) -> ClaudeResult:
        """Text analysis with one or more page images (vision re-check)."""
        content: list[dict[str, Any]] = []
        for image_bytes, media_type in images:
            b64 = base64.standard_b64encode(image_bytes).decode("ascii")
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type or "image/jpeg",
                        "data": b64,
                    },
                }
            )
        content.append({"type": "text", "text": user_text})
        messages = [{"role": "user", "content": content}]
        return await self._create(
            messages=messages,
            system=system,
            max_tokens=max_tokens or self.settings.metadata_max_tokens,
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None


def extract_json_object(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Empty response")
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw, re.IGNORECASE)
    if fence:
        raw = fence.group(1).strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        data = json.loads(raw[start : end + 1])
        if isinstance(data, dict):
            return data
    raise ValueError("Could not parse JSON from Claude response")
