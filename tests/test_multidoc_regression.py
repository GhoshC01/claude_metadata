"""Regression: multi-document administrative PDF dynamics — no hardcoded sample values.

Scenario shape (positions are intentional, values are synthetic):
- Page 1: registration receipt (supporting) with receipt / registration numbers
- Middle page: office file header with FY + section/department; File No blank
- Near end: final approval order for the primary administrative purpose
- Several unrelated reference numbers exist; must not become File No
"""

from __future__ import annotations

import json

import pytest

from services.claude_service import ClaudeResult
from services.metadata_service import MetadataService
from services.page_profile import parse_ocr_response


def _synthetic_ocr() -> str:
    return "\n\n".join(
        [
            "----- Page 1 -----\n"
            "पावती Original\nपावती क्रं.: 55001 दिनांक: 07/10/2017\n"
            "दस्तऐवजाचा अनुक्रमांक: REG-9900-2017\nदस्तऐवजाचा प्रकार : खरेदीखत\n",
            "----- Page 2 -----\nCHALLAN GRN MH009999 Year 2017-2018 Registration Fee\n",
            "----- Page 6 -----\n"
            "OFFICE FILE HEADER\nFile No . :\n"
            "Section :- नियोजन विभाग\n"
            "Subject :- निवासी अभिन्यास मंजुरीबाबत\n"
            "Financial Year: २०१७-२०१८\n"
            "NOTES AND ORDERS\n",
            "----- Page 9 -----\n"
            "संदर्भ क्र. OUT/445/2017\nसर्वे नंबर ४२\n"
            "अर्ज क्र. APP/12/2017\n",
            "----- Page 11 -----\n"
            "अंतिम मंजुरी आदेश\n"
            "विषय :- निवासी अभिन्यास अंतिम मंजुरी\n"
            "नियोजन विभाग यांचे आदेश\n"
            "अटींना अधीन राहून अंतिम मंजुरी देण्यात येत आहे.\n",
        ]
    )


def _synthetic_profiles() -> list[dict]:
    return [
        {
            "page_number": 1,
            "document_type": "registration_receipt",
            "document_role": "supporting_receipt",
            "organization": "Sub Registrar",
            "department": None,
            "section": None,
            "subject": None,
            "file_number": None,
            "record_number": None,
            "financial_year": None,
            "important_entities": [],
            "supporting_evidence": ["registration receipt"],
            "identifier_candidates": [
                {"value": "55001", "id_type": "receipt_number", "note": ""},
                {
                    "value": "REG-9900-2017",
                    "id_type": "registration_document_number",
                    "note": "",
                },
            ],
        },
        {
            "page_number": 2,
            "document_type": "payment_challan",
            "document_role": "supporting_payment",
            "organization": None,
            "department": None,
            "section": None,
            "subject": None,
            "file_number": None,
            "record_number": None,
            "financial_year": "2017-2018",
            "important_entities": [],
            "supporting_evidence": [],
            "identifier_candidates": [
                {"value": "MH009999", "id_type": "grn", "note": ""}
            ],
        },
        {
            "page_number": 6,
            "document_type": "file_cover",
            "document_role": "office_file_header",
            "organization": "Municipal Corporation",
            "department": "नियोजन विभाग",
            "section": "नियोजन विभाग",
            "subject": "निवासी अभिन्यास मंजुरीबाबत",
            "file_number": None,
            "record_number": None,
            "financial_year": "2017-2018",
            "important_entities": [],
            "supporting_evidence": ["file header FY"],
            "identifier_candidates": [],
        },
        {
            "page_number": 9,
            "document_type": "correspondence",
            "document_role": "correspondence",
            "organization": None,
            "department": None,
            "section": None,
            "subject": None,
            "file_number": None,
            "record_number": None,
            "financial_year": None,
            "important_entities": [],
            "supporting_evidence": [],
            "identifier_candidates": [
                {"value": "OUT/445/2017", "id_type": "outward_number", "note": ""},
                {"value": "४२", "id_type": "survey_number", "note": ""},
                {"value": "APP/12/2017", "id_type": "application_number", "note": ""},
            ],
        },
        {
            "page_number": 11,
            "document_type": "approval_order",
            "document_role": "approval_order",
            "organization": "Municipal Corporation",
            "department": "नियोजन विभाग",
            "section": None,
            "subject": "निवासी अभिन्यास अंतिम मंजुरी",
            "file_number": None,
            "record_number": None,
            "financial_year": None,
            "important_entities": [],
            "supporting_evidence": ["final approval"],
            "identifier_candidates": [],
        },
    ]


@pytest.mark.asyncio
async def test_multidoc_extract_uses_profiles_and_rejects_receipt_as_file_no(
    monkeypatch: pytest.MonkeyPatch,
):
    service = MetadataService()
    captured: dict = {}

    async def fake_analyze_text(*, system: str, user_text: str, max_tokens=None):
        captured["user_text"] = user_text
        captured["system"] = system
        # Intentionally imperfect model output (common failure modes)
        return ClaudeResult(
            text=json.dumps(
                {
                    "Department Name": "Municipal Corporation (Town Planning Department)",
                    "Sub Department Name": "Town Planning Department",
                    "Folder Name": None,
                    "FILE NAME": "case.pdf",
                    "File No": "55001",
                    "Keyword": "sale deed, final residential layout approval, survey no 42",
                    "Year": "2017",
                    "additional key words": "receipt, development fee",
                    "Category Name": "Registered sale deed and layout approval documents",
                    "Page No": 11,
                    "RECORD NO": None,
                    "_primary_pages": [6, 11],
                    "_identifier_bucket": {
                        "administrative_file_number": None,
                        "registration_document_number": "REG-9900-2017",
                        "receipt_number": "55001",
                        "survey_number": "42",
                        "outward_number": "OUT/445/2017",
                        "application_number": "APP/12/2017",
                        "record_number": None,
                    },
                    "_evidence": {
                        "File No": {
                            "value": "55001",
                            "source_page": 1,
                            "source_text": "पावती क्रं.: 55001",
                            "evidence_type": "receipt",
                            "needs_review": True,
                            "confidence": "low",
                        },
                        "Year": {
                            "value": "2017",
                            "source_page": 1,
                            "confidence": "medium",
                            "needs_review": True,
                        },
                        "Department Name": {
                            "value": "Town Planning Department",
                            "source_page": 6,
                            "confidence": "high",
                            "needs_review": False,
                        },
                    },
                    "_unclear_fields": ["File No", "Year"],
                    "_recheck_pages": [6],
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="mock",
        )

    monkeypatch.setattr(service.claude, "analyze_text", fake_analyze_text)
    monkeypatch.setattr(service.claude, "estimate_cost", lambda i, o: 0.0)

    record, usage = await service.extract(
        ocr_text=_synthetic_ocr(),
        file_name="case.pdf",
        folder_name=None,
        page_count=11,
        page_profiles=_synthetic_profiles(),
    )

    # Profiles must be part of the metadata prompt (no extra OCR classification call)
    assert "PAGE PROFILES" in captured["user_text"]
    assert "office_file_header" in captured["user_text"]
    assert "supporting_receipt" in captured["user_text"]

    api = record.to_api_dict()
    # Only public fields
    assert set(api.keys()) == {
        "Department Name",
        "Sub Department Name",
        "Folder Name",
        "FILE NAME",
        "File No",
        "Keyword",
        "Year",
        "additional key words",
        "Category Name",
        "Page No",
        "RECORD NO",
    }
    assert "_evidence" not in api

    # Receipt number must not become File No; blank admin file no stays null
    assert api["File No"] is None
    assert api["RECORD NO"] is None

    # Department hierarchy cleanup — English values
    assert api["Department Name"] == "Town Planning Department"
    assert api["Sub Department Name"] is None

    # Year from weak receipt evidence should not invent FY here (needs_review/low path)
    # After gates Year may be null; if present must be valid form — never a receipt-only guess forced
    if api["Year"] is not None:
        assert api["Year"] in {"2017", "2017-2018"}

    assert api["FILE NAME"] == "case.pdf"
    assert api["Page No"] == 11
    assert usage["api_calls"] == 1


def test_ocr_combined_response_keeps_text_separate_from_profile():
    raw = json.dumps(
        {
            "ocr_text": "NOTES AND ORDERS\nSubject: layout",
            "document_type": "office_notes",
            "document_role": "notes_and_orders",
            "organization": None,
            "department": "नियोजन विभाग",
            "section": None,
            "subject": "layout",
            "file_number": None,
            "record_number": None,
            "financial_year": "2015-2016",
            "important_entities": [],
            "supporting_evidence": [],
            "identifier_candidates": [],
        },
        ensure_ascii=False,
    )
    text, profile = parse_ocr_response(raw, page_number=4)
    assert "NOTES AND ORDERS" in text
    assert profile["document_role"] == "notes_and_orders"
    assert profile["financial_year"] == "2015-2016"
    # Full FY preserved at profile layer
    assert MetadataService._validate_year(profile["financial_year"]) == "2015-2016"


def test_normalize_preferred_shape_from_primary_signals():
    """Validation path when model already follows primary-doc guidance (English)."""
    service = MetadataService()
    record = service._normalize(
        {
            "Department Name": "Town Planning Department",
            "Sub Department Name": None,
            "File No": None,
            "Keyword": "final residential layout approval, survey no 42, development fee",
            "Year": "२०१७-२०१८",
            "additional key words": "receipt, OUT/445/2017, planning",
            "Category Name": "Final residential layout approval",
            "RECORD NO": None,
            "_identifier_bucket": {
                "administrative_file_number": None,
                "receipt_number": "55001",
                "survey_number": "42",
            },
            "_evidence": {
                "Year": {
                    "value": "2017-2018",
                    "source_page": 6,
                    "evidence_type": "file_header_fy",
                    "confidence": "high",
                    "needs_review": False,
                },
                "File No": {
                    "value": None,
                    "source_page": 6,
                    "confidence": "high",
                    "needs_review": False,
                },
            },
        },
        file_name="case.pdf",
        folder_name=None,
        page_count=11,
    )
    api = record.to_api_dict()
    assert api["Department Name"] == "Town Planning Department"
    assert api["Sub Department Name"] is None
    assert api["File No"] is None
    assert api["Year"] == "2017-2018"
    assert api["Category Name"] == "Final residential layout approval"
    assert "layout approval" in (api["Keyword"] or "").lower()
