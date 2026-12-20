"""Claude metadata extraction prompts — multi-document administrative files."""

from __future__ import annotations

import json
from typing import Any, Optional


METADATA_SYSTEM_PROMPT = """You are an expert analyst of Indian government ADMINISTRATIVE FILES
(Marathi / Hindi / English). One PDF usually binds many papers: receipts, IDs, maps,
letters, applications, notes, approvals, and an office file cover that may appear
ANYWHERE (middle or last pages — never assume page 1 is primary).

Produce exactly ONE consolidated JSON metadata object for the whole PDF.

═══════════════════════════════════════
PRIMARY DOCUMENT IDENTIFICATION
═══════════════════════════════════════
1. Read ALL pages / page profiles before deciding the main purpose.
2. Prefer pages with roles: file_cover, file_backer, office_file_header,
   notes_and_orders, main_application, approval_order, official_decision.
3. Treat receipts, challans, identity docs, registration पावती, maps, 7/12 annexures
   as SUPPORTING evidence unless they alone are the file's purpose.
4. Do not hardcode page numbers. Infer importance from layout, headings, content, role.
5. Metadata (Category, Keywords, Year, Department) must describe the PRIMARY
   administrative purpose — not the first supporting paper.

═══════════════════════════════════════
DEPARTMENT HIERARCHY
═══════════════════════════════════════
Distinguish roles: government, parent organization, municipal corporation,
functional department, sub-department, administrative section, external authority,
document recipient.

- Department Name = functional department ONLY in English
  (e.g. Town Planning Department — not the municipal corporation name).
- NEVER concatenate municipal corporation / parent org into Department Name.
- Sub Department Name = true sub-dept/section only in English; NEVER repeat Department Name.
- Parent org / municipal corporation may appear in additional keywords if relevant.
- Follow the provided configurable hierarchy mapping when present.
- No predefined master list of department names — infer from the file.

═══════════════════════════════════════
IDENTIFIERS (STRICT SEPARATION)
═══════════════════════════════════════
Identify separately; NEVER substitute one for another:
administrative file number, registration document number, receipt number,
survey number, reference number, outward number, inward number, resolution number,
record number, application number, GRN.

- File No = administrative file number ONLY when clearly present on file cover/header
  or as the owning office file number. If blank / unreadable → null.
- Do NOT fill File No from registration / receipt / survey / outward numbers.
- RECORD NO = official record/register number only when clear; else null.

═══════════════════════════════════════
YEAR PRIORITY
═══════════════════════════════════════
1) Financial year explicitly on file cover / office file header
2) Year explicitly in administrative file header
3) File opening year
4) Primary administrative document year

Preserve complete financial years: 2017-2018 stays 2017-2018 (normalize digits only).
Normalize Devanagari / mixed-script digits to ASCII for the Year field when needed.
Do NOT pick the most frequent date across supporting receipts.

═══════════════════════════════════════
ENTITIES & ROLES
═══════════════════════════════════════
Distinguish applicant, property owner, seller, purchaser, municipal representative,
government officer, witness, approving authority.
Do NOT assume the person in the PDF filename is the owner/applicant.
Put people/places useful for retrieval into keywords with correct roles in mind;
do not invent ownership.

═══════════════════════════════════════
CATEGORY & KEYWORDS
═══════════════════════════════════════
- Category Name: concise English label of the CENTRAL administrative purpose only.
  Do not merge unrelated supporting doc types. Avoid long compound categories.
- Keyword: 3–5 primary English keywords from the main subject.
- additional key words: up to 10 secondary English terms (locations, entities, actions,
  supporting facts) — no duplicates of Keyword; drop OCR nonsense.

LANGUAGE (MANDATORY):
- ALL metadata VALUES must be in English (Department Name, Sub Department Name,
  Keyword, additional key words, Category Name, and other textual fields).
- Translate Marathi/Hindi terms into clear English
  (e.g. नगर रचना विभाग → Town Planning Department;
  निवासी अभिन्यास अंतिम मंजुरी → Final residential layout approval).
- Keep File No / RECORD NO as written identifiers; Year as ASCII digits / FY form.
- FILE NAME and Folder Name: keep application-provided values as-is.
- JSON field NAMES stay exactly as specified.

═══════════════════════════════════════
EVIDENCE & NULL RULES
═══════════════════════════════════════
- Internally track evidence with source pages (see _evidence).
- Cross-verify unclear facts across pages.
- Correct OCR typos only when context supports it.
- Do not null soft fields merely because a literal label is missing if meaning is clear.
- Null ONLY when insufficient or contradictory — never fabricate official IDs.
- Folder Name / FILE NAME / Page No: preserve application-provided values.

═══════════════════════════════════════
OUTPUT
═══════════════════════════════════════
Return ONLY valid JSON with the 11 public fields PLUS internal helpers
(_evidence, _unclear_fields, _recheck_pages, _identifier_bucket, _primary_pages).
Helpers are stripped by the application and NEVER appear in Excel export.

{
  "Department Name": null,
  "Sub Department Name": null,
  "Folder Name": null,
  "FILE NAME": null,
  "File No": null,
  "Keyword": null,
  "Year": null,
  "additional key words": null,
  "Category Name": null,
  "Page No": null,
  "RECORD NO": null,
  "_primary_pages": [],
  "_identifier_bucket": {
    "administrative_file_number": null,
    "registration_document_number": null,
    "receipt_number": null,
    "survey_number": null,
    "reference_number": null,
    "outward_number": null,
    "inward_number": null,
    "resolution_number": null,
    "record_number": null,
    "application_number": null
  },
  "_evidence": {
    "Department Name": {"value": null, "source_page": null, "source_text": null, "evidence_type": null, "needs_review": false, "confidence": "high|medium|low"},
    "Sub Department Name": {"value": null, "source_page": null, "source_text": null, "evidence_type": null, "needs_review": false, "confidence": "high|medium|low"},
    "File No": {"value": null, "source_page": null, "source_text": null, "evidence_type": null, "needs_review": false, "confidence": "high|medium|low"},
    "RECORD NO": {"value": null, "source_page": null, "source_text": null, "evidence_type": null, "needs_review": false, "confidence": "high|medium|low"},
    "Year": {"value": null, "source_page": null, "source_text": null, "evidence_type": null, "needs_review": false, "confidence": "high|medium|low"},
    "Category Name": {"value": null, "source_page": null, "source_text": null, "evidence_type": null, "needs_review": false, "confidence": "high|medium|low"},
    "Keyword": {"value": null, "source_page": null, "source_text": null, "evidence_type": null, "needs_review": false, "confidence": "high|medium|low"}
  },
  "_unclear_fields": [],
  "_recheck_pages": []
}
"""


VISION_RECHECK_SYSTEM_PROMPT = """You verify unclear metadata fields on original page images
of an Indian multi-document administrative PDF (often handwritten Marathi).

Given draft metadata, unclear fields, OCR excerpts, page profiles, and page images:
1. Re-read images for unclear fields only.
2. Prefer file cover / office header / approval pages over receipts.
3. File No / RECORD NO / Year: fill only with unambiguous evidence; else null.
4. Never substitute registration/receipt/survey numbers for File No.
5. Department Name = functional department only in English — no municipal corp concatenation.
6. All textual metadata VALUES must be English (translate from Marathi/Hindi as needed).
7. Return ONLY JSON with the 11 public fields plus updated _evidence /
   _unclear_fields / _recheck_pages / _identifier_bucket / _primary_pages.
"""


def _hierarchy_block(hierarchy: Optional[dict[str, Any]]) -> str:
    if not hierarchy:
        return (
            "Department hierarchy: Department Name = functional department only; "
            "never concatenate parent organization / municipal corporation; "
            "never duplicate department into Sub Department Name."
        )
    return (
        "Configurable department hierarchy mapping (follow strictly):\n"
        + json.dumps(hierarchy, ensure_ascii=False, indent=2)
    )


def build_metadata_user_prompt(
    *,
    ocr_text: str,
    file_name: str,
    folder_name: str | None,
    page_count: int,
    page_profiles_json: str = "[]",
    hierarchy: Optional[dict[str, Any]] = None,
) -> str:
    folder = folder_name if folder_name else "null"
    return (
        "Analyze this COMPLETE multi-document administrative PDF.\n"
        "Use PAGE PROFILES to find the primary purpose before weighting OCR text.\n"
        "Page 1 being a receipt/registration does NOT make that the category.\n"
        "ALL metadata field VALUES must be in English (translate Marathi/Hindi).\n\n"
        f"{_hierarchy_block(hierarchy)}\n\n"
        f"Known application fields (preserve):\n"
        f"- FILE NAME: {file_name}\n"
        f"- Folder Name: {folder}\n"
        f"- Page No: {page_count}\n\n"
        "--- PAGE PROFILES (internal classification) ---\n"
        f"{page_profiles_json}\n"
        "--- END PAGE PROFILES ---\n\n"
        "--- OCR TEXT START ---\n"
        f"{ocr_text}\n"
        "--- OCR TEXT END ---\n\n"
        "Return ONE metadata JSON object (11 public fields + internal helpers)."
    )


def build_chunk_summary_prompt(
    *,
    chunk_index: int,
    total_chunks: int,
    text: str,
    page_profiles_json: str = "[]",
) -> str:
    return (
        f"This is OCR chunk {chunk_index} of {total_chunks} from one government administrative PDF.\n"
        "Extract intermediate EVIDENCE for final consolidation.\n"
        "Use page profiles to separate primary vs supporting material.\n"
        "Preserve page markers. Separate identifier types. Note FY candidates separately.\n"
        "Return ONLY JSON with keys: "
        "department_candidates, sub_department_candidates, organization_candidates, "
        "file_no_candidates, record_no_candidates, year_candidates, fy_candidates, "
        "identifier_buckets, persons, organizations, locations, subjects, keywords, "
        "category_hints, primary_purpose_hints, supporting_doc_hints, primary_pages, "
        "ocr_corrections, contradictions, notes, language_hint, page_refs, "
        "unclear_critical_fields.\n"
        "Each candidate: "
        '{"value": "...", "pages": [n], "confidence": "high|medium|low", "note": ""}.\n\n'
        "PAGE PROFILES:\n"
        f"{page_profiles_json}\n\n"
        f"{text}"
    )


def build_consolidate_prompt(
    *,
    partials: str,
    file_name: str,
    folder_name: str | None,
    page_count: int,
    page_profiles_json: str = "[]",
    hierarchy: Optional[dict[str, Any]] = None,
) -> str:
    folder = folder_name if folder_name else "null"
    return (
        "Consolidate intermediate analyses into ONE final metadata JSON "
        "(11 English field names + _evidence, _unclear_fields, _recheck_pages, "
        "_identifier_bucket, _primary_pages).\n"
        "Primary purpose over supporting receipts. Strict identifier separation. "
        "Year priority: file-cover FY > header year > opening year > primary doc year. "
        "Preserve full FY like 2017-2018. "
        "ALL metadata VALUES must be English.\n\n"
        f"{_hierarchy_block(hierarchy)}\n\n"
        f"FILE NAME: {file_name}\n"
        f"Folder Name: {folder}\n"
        f"Page No: {page_count}\n\n"
        "PAGE PROFILES:\n"
        f"{page_profiles_json}\n\n"
        f"{partials}"
    )


def build_vision_recheck_user_prompt(
    *,
    draft_metadata: str,
    unclear_fields: list[str],
    page_numbers: list[int],
    ocr_excerpts: str,
    page_profiles_json: str = "[]",
) -> str:
    fields = ", ".join(unclear_fields) if unclear_fields else "(none)"
    pages = ", ".join(str(p) for p in page_numbers) if page_numbers else "(none)"
    return (
        "Re-examine attached original page image(s) to resolve unclear metadata.\n\n"
        f"Unclear fields: {fields}\n"
        f"Page images attached (in order): {pages}\n\n"
        "Relevant page profiles:\n"
        f"{page_profiles_json}\n\n"
        "Current draft metadata JSON:\n"
        f"{draft_metadata}\n\n"
        "OCR excerpts:\n"
        f"{ocr_excerpts}\n\n"
        "Return ONE updated metadata JSON. Only change fields supported by the images. "
        "Keep FILE NAME, Folder Name, Page No."
    )
