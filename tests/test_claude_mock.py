"""Mocked Claude service tests — no paid API calls."""

from __future__ import annotations

import pytest

from services.claude_service import ClaudeResult, ClaudeService
from services.metadata_service import MetadataService


@pytest.mark.asyncio
async def test_metadata_extract_mocked(monkeypatch: pytest.MonkeyPatch):
    service = MetadataService()

    async def fake_analyze_text(*, system: str, user_text: str, max_tokens=None):
        return ClaudeResult(
            text=(
                '{"Department Name": "Revenue Department", "Sub Department Name": null, '
                '"Folder Name": null, "FILE NAME": "a.pdf", "File No": "123/45", '
                '"Keyword": "land, survey, record", "Year": "2019", '
                '"additional key words": "village, map", "Category Name": "Land record", '
                '"Page No": 2, "RECORD NO": null, '
                '"_evidence": {"File No": {"pages": [1], "confidence": "high", "note": ""}}, '
                '"_unclear_fields": [], "_recheck_pages": []}'
            ),
            input_tokens=100,
            output_tokens=50,
            model="mock",
        )

    monkeypatch.setattr(service.claude, "analyze_text", fake_analyze_text)
    monkeypatch.setattr(
        service.claude,
        "estimate_cost",
        lambda i, o: 0.001,
    )

    record, usage = await service.extract(
        ocr_text="----- Page 1 -----\nजमीन नोंद फाइल",
        file_name="a.pdf",
        folder_name="फोल्डर",
        page_count=2,
        page_profiles=[
            {
                "page_number": 1,
                "document_type": "land_record",
                "document_role": "primary_candidate",
                "organization": None,
                "department": "Revenue Department",
                "section": None,
                "subject": "Land record",
                "file_number": "123/45",
                "record_number": None,
                "financial_year": None,
                "important_entities": [],
                "supporting_evidence": [],
                "identifier_candidates": [],
            }
        ],
    )
    assert record.department_name == "Revenue Department"
    assert record.file_name == "a.pdf"
    assert record.folder_name == "फोल्डर"
    assert record.page_no == 2
    assert usage["api_calls"] == 1


def test_cost_estimate():
    svc = ClaudeService()
    # defaults 3 + 15 per MTok
    cost = svc.estimate_cost(1_000_000, 1_000_000)
    assert cost == 18.0
