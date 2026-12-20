"""Page-level OCR + classification helpers (internal; not exported in Excel)."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from services.claude_service import extract_json_object

PAGE_PROFILE_KEYS = (
    "page_number",
    "document_type",
    "document_role",
    "organization",
    "department",
    "section",
    "subject",
    "file_number",
    "record_number",
    "financial_year",
    "important_entities",
    "supporting_evidence",
    "identifier_candidates",
)

# Roles that often carry the PRIMARY administrative purpose of a multi-doc file
PRIMARY_ROLES = frozenset(
    {
        "file_cover",
        "file_backer",
        "office_file_header",
        "office_notes",
        "notes_and_orders",
        "main_application",
        "approval_order",
        "official_decision",
        "primary_candidate",
    }
)

SUPPORTING_ROLES = frozenset(
    {
        "supporting",
        "supporting_receipt",
        "supporting_payment",
        "supporting_identity",
        "supporting_map",
        "supporting_certificate",
        "supporting_land_record",
        "supporting_registration",
        "attachment",
        "challan",
        "invoice",
    }
)

_BLANK = "[BLANK_PAGE]"


def empty_page_profile(page_number: int) -> dict[str, Any]:
    return {
        "page_number": page_number,
        "document_type": None,
        "document_role": None,
        "organization": None,
        "department": None,
        "section": None,
        "subject": None,
        "file_number": None,
        "record_number": None,
        "financial_year": None,
        "important_entities": [],
        "supporting_evidence": [],
        "identifier_candidates": [],
    }


def parse_ocr_response(raw: str, *, page_number: int) -> tuple[str, dict[str, Any]]:
    """Split a combined OCR+classification response into plain text + profile.

    Accepts JSON (preferred) or legacy plain-text OCR. Never raises on bad JSON —
    falls back to treating the whole response as OCR text.
    """
    text = (raw or "").strip()
    profile = empty_page_profile(page_number)

    if not text:
        return "", profile

    if text == _BLANK or text.upper() == _BLANK:
        profile["document_type"] = "blank"
        profile["document_role"] = "blank"
        return _BLANK, profile

    data: Optional[dict[str, Any]] = None
    if text.startswith("{") or "```" in text[:40]:
        try:
            data = extract_json_object(text)
        except ValueError:
            data = None

    if not isinstance(data, dict):
        return text, profile

    ocr_text = data.get("ocr_text")
    if ocr_text is None:
        # Some models use "text" instead of ocr_text
        ocr_text = data.get("text")
    if not isinstance(ocr_text, str):
        # JSON without readable text — keep raw payload out of OCR corpus
        ocr_text = ""

    ocr_text = ocr_text.strip()
    if ocr_text.upper() == _BLANK or (not ocr_text and data.get("document_type") == "blank"):
        profile["document_type"] = "blank"
        profile["document_role"] = "blank"
        return _BLANK, profile

    for key in PAGE_PROFILE_KEYS:
        if key == "page_number":
            profile["page_number"] = page_number
            continue
        if key not in data:
            continue
        value = data[key]
        if key in {"important_entities", "supporting_evidence", "identifier_candidates"}:
            if isinstance(value, list):
                profile[key] = value
            elif value is None:
                profile[key] = []
        else:
            if value is None or (isinstance(value, str) and not value.strip()):
                profile[key] = None
            else:
                profile[key] = value if not isinstance(value, str) else value.strip()

    profile["page_number"] = page_number
    return ocr_text or text, profile


def compact_profiles_for_prompt(profiles: list[dict[str, Any]]) -> str:
    """Compact page profiles for metadata prompts (no full OCR duplication)."""
    rows: list[dict[str, Any]] = []
    for p in profiles:
        if not p:
            continue
        role = (p.get("document_role") or "").lower()
        row = {
            "page": p.get("page_number"),
            "type": p.get("document_type"),
            "role": p.get("document_role"),
            "org": p.get("organization"),
            "dept": p.get("department"),
            "section": p.get("section"),
            "subject": p.get("subject"),
            "file_number": p.get("file_number"),
            "record_number": p.get("record_number"),
            "fy": p.get("financial_year"),
            "entities": (p.get("important_entities") or [])[:8],
            "ids": (p.get("identifier_candidates") or [])[:8],
            "is_primary_signal": role in PRIMARY_ROLES,
            "is_supporting": role in SUPPORTING_ROLES or role.startswith("supporting"),
        }
        rows.append(row)
    return json.dumps(rows, ensure_ascii=False, indent=2)


def collect_profiles_from_job(job: dict[str, Any]) -> list[dict[str, Any]]:
    pages = job.get("pages") or {}
    out: list[dict[str, Any]] = []
    for n in range(1, int(job.get("total_pages") or 0) + 1):
        entry = pages.get(str(n)) or {}
        profile = entry.get("page_profile")
        if isinstance(profile, dict):
            profile = dict(profile)
            profile["page_number"] = n
            out.append(profile)
        else:
            out.append(empty_page_profile(n))
    return out


def primary_signal_pages(profiles: list[dict[str, Any]]) -> list[int]:
    pages: list[int] = []
    for p in profiles:
        role = str(p.get("document_role") or "").lower()
        if role in PRIMARY_ROLES:
            try:
                pages.append(int(p.get("page_number")))
            except (TypeError, ValueError):
                pass
    return pages
