"""Unit tests for metadata validation / evidence gates — no live Claude calls."""

from __future__ import annotations

from services.metadata_service import MetadataService


def test_strip_internal_evidence():
    raw = {
        "Department Name": "Revenue Department",
        "File No": "123/45",
        "_evidence": {"File No": {"pages": [1], "confidence": "high"}},
        "_unclear_fields": ["Year"],
        "_recheck_pages": [1],
        "_identifier_bucket": {"receipt_number": "99"},
        "_primary_pages": [4],
    }
    public = MetadataService.strip_internal(raw)
    assert "_evidence" not in public
    assert "_identifier_bucket" not in public
    assert public["Department Name"] == "Revenue Department"
    assert public["File No"] == "123/45"


def test_validate_year_preserves_full_fy_and_digits():
    assert MetadataService._validate_year("2017-2018") == "2017-2018"
    assert MetadataService._validate_year("2015-2016") == "2015-2016"
    assert MetadataService._validate_year("2017-18") == "2017-2018"
    assert MetadataService._validate_year("२०१७-२०१८") == "2017-2018"
    assert MetadataService._validate_year("2019") == "2019"
    assert MetadataService._validate_year("not a year") is None
    assert MetadataService._validate_year("1857") is None
    assert MetadataService._validate_year(None) is None


def test_validate_identifier_rejects_prose():
    assert MetadataService._validate_identifier("ABC/12/2019", field="File No") == "ABC/12/2019"
    assert MetadataService._validate_identifier("see page three for details here", field="File No") is None
    assert MetadataService._validate_identifier("no-digits-here", field="File No") is None
    assert MetadataService._validate_identifier("१२/२०१९", field="File No") == "12/2019"
    assert MetadataService._validate_identifier("12[?]/[?]", field="File No") is None


def test_evidence_gate_nulls_low_confidence_file_no():
    data = {
        "File No": "99/XX",
        "Year": "2020",
        "_evidence": {
            "File No": {
                "value": "99/XX",
                "source_page": 1,
                "confidence": "low",
                "needs_review": False,
                "note": "unclear",
            },
            "Year": {
                "value": "2020",
                "source_page": 1,
                "confidence": "high",
                "needs_review": False,
                "note": "",
            },
        },
    }
    gated = MetadataService().apply_evidence_gates(data)
    assert gated["File No"] is None
    assert gated["Year"] == "2020"


def test_department_hierarchy_no_concat_no_duplicate():
    service = MetadataService()
    data = {
        "Department Name": "Municipal Corporation, City (Town Planning Department)",
        "Sub Department Name": "Town Planning Department",
        "Keyword": "a, b, c",
        "Year": "2017-2018",
    }
    cleaned = service._dedupe_department_fields(dict(data))
    assert cleaned["Department Name"] == "Town Planning Department"
    assert cleaned["Sub Department Name"] is None


def test_file_no_not_replaced_by_receipt_number():
    service = MetadataService()
    data = {
        "File No": "10318",
        "RECORD NO": None,
        "_identifier_bucket": {
            "administrative_file_number": None,
            "receipt_number": "10318",
            "registration_document_number": "PBN1-5620-2017",
            "survey_number": "19",
        },
        "_evidence": {
            "File No": {"confidence": "medium", "source_page": 1, "needs_review": False},
        },
    }
    record = service._normalize(
        data, file_name="sample.pdf", folder_name=None, page_count=10
    )
    # Receipt number must not survive as File No
    assert record.file_no is None


def test_normalize_preserves_app_fields():
    service = MetadataService()
    record = service._normalize(
        {
            "Department Name": "  Test  ",
            "File No": "A/1",
            "Year": "2021",
            "Keyword": "a, b, c",
            "_evidence": {
                "File No": {
                    "value": "A/1",
                    "source_page": 1,
                    "confidence": "high",
                    "needs_review": False,
                }
            },
        },
        file_name="doc.pdf",
        folder_name="Folder",
        page_count=4,
    )
    assert record.department_name == "Test"
    assert record.file_no == "A/1"
    assert record.file_name == "doc.pdf"
    assert record.folder_name == "Folder"
    assert record.page_no == 4
    api = record.to_api_dict()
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


def test_page_excerpts():
    ocr = (
        "----- Page 1 -----\nHeader A\n"
        "----- Page 2 -----\nBody B\n"
        "----- Page 3 -----\nFooter C\n"
    )
    text = MetadataService._page_excerpts(ocr, [2, 3])
    assert "Page 2" in text
    assert "Body B" in text
    assert "Page 1" not in text


def test_select_recheck_prefers_primary_pages():
    service = MetadataService()
    data = {
        "File No": None,
        "_unclear_fields": ["File No", "Year"],
        "_recheck_pages": [],
        "_primary_pages": [7],
        "_evidence": {},
    }
    profiles = [
        {"page_number": 1, "document_role": "supporting_receipt"},
        {"page_number": 7, "document_role": "office_file_header"},
    ]
    unclear, pages = service._select_recheck_pages(
        data, page_count=10, max_pages=2, page_profiles=profiles
    )
    assert "File No" in unclear
    assert pages[0] == 7


def test_keyword_english_drops_devanagari_only():
    service = MetadataService()
    out = service.validate_public_fields(
        {
            "Keyword": "अभिन्यास अंतिम मंजुरी, Layout Approval, Survey No 19",
            "additional key words": "परभणी, Town Planning, Development Fee",
            "Category Name": "Final residential layout approval",
            "Year": "2017-2018",
        }
    )
    assert "Layout Approval" in (out["Keyword"] or "")
    assert "Survey No 19" in (out["Keyword"] or "")
    assert "अभिन्यास" not in (out["Keyword"] or "")
    assert "Town Planning" in (out["additional key words"] or "")
    assert "परभणी" not in (out["additional key words"] or "")
