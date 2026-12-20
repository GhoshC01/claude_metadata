"""Page OCR+classification parsing and profile helpers."""

from __future__ import annotations

import json

from services.page_profile import (
    compact_profiles_for_prompt,
    parse_ocr_response,
    primary_signal_pages,
)


def test_parse_ocr_json_combined():
    raw = json.dumps(
        {
            "ocr_text": "पावती क्रं.: 10318",
            "document_type": "registration_receipt",
            "document_role": "supporting_receipt",
            "organization": "Sub Registrar",
            "department": None,
            "section": None,
            "subject": None,
            "file_number": None,
            "record_number": None,
            "financial_year": None,
            "important_entities": [{"name": "A", "role": "applicant"}],
            "supporting_evidence": ["receipt"],
            "identifier_candidates": [
                {"value": "10318", "id_type": "receipt_number", "note": ""}
            ],
        },
        ensure_ascii=False,
    )
    text, profile = parse_ocr_response(raw, page_number=1)
    assert text == "पावती क्रं.: 10318"
    assert profile["document_role"] == "supporting_receipt"
    assert profile["page_number"] == 1
    assert profile["identifier_candidates"][0]["id_type"] == "receipt_number"


def test_parse_legacy_plain_text():
    text, profile = parse_ocr_response("plain OCR line", page_number=3)
    assert text == "plain OCR line"
    assert profile["page_number"] == 3
    assert profile["document_role"] is None


def test_parse_blank():
    text, profile = parse_ocr_response("[BLANK_PAGE]", page_number=2)
    assert text == "[BLANK_PAGE]"
    assert profile["document_role"] == "blank"


def test_primary_signal_pages_dynamic():
    profiles = [
        {"page_number": 1, "document_role": "supporting_receipt"},
        {"page_number": 7, "document_role": "office_file_header"},
        {"page_number": 12, "document_role": "approval_order"},
    ]
    assert primary_signal_pages(profiles) == [7, 12]
    blob = compact_profiles_for_prompt(profiles)
    assert "office_file_header" in blob
    assert '"is_primary_signal": true' in blob
