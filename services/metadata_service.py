"""Complete-document metadata extraction with page-profile awareness,
hierarchical chunking, validation, and selective vision re-check.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from config import Settings, get_department_hierarchy, get_settings
from prompts.metadata_prompt import (
    METADATA_SYSTEM_PROMPT,
    VISION_RECHECK_SYSTEM_PROMPT,
    build_chunk_summary_prompt,
    build_consolidate_prompt,
    build_metadata_user_prompt,
    build_vision_recheck_user_prompt,
)
from schemas.response import MetadataRecord
from services.claude_service import ClaudeService, extract_json_object
from services.page_profile import compact_profiles_for_prompt, primary_signal_pages

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_CHARS = 120_000

PUBLIC_FIELDS = (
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
)

STRICT_IDENTIFIER_FIELDS = frozenset({"File No", "RECORD NO", "Year"})

SOFT_FIELDS = frozenset(
    {
        "Department Name",
        "Sub Department Name",
        "Keyword",
        "additional key words",
        "Category Name",
    }
)

CRITICAL_RECHECK_FIELDS = frozenset(
    {"File No", "RECORD NO", "Year", "Department Name", "Sub Department Name"}
)

INTERNAL_KEYS = frozenset(
    {
        "_evidence",
        "_unclear_fields",
        "_recheck_pages",
        "_document_role",
        "_identifier_bucket",
        "_primary_pages",
    }
)

# Digits: Devanagari → ASCII
_DIGIT_TRANS = str.maketrans("०१२३४५६७८९૦૧૨૩૪૫૬૭૮૯", "01234567890123456789")

_YEAR_SINGLE_RE = re.compile(r"^(?:19|20)\d{2}$")
_YEAR_FY_RE = re.compile(
    r"^(?:19|20)\d{2}\s*[-–/]\s*(?:(?:19|20)\d{2}|\d{2})$"
)

_ID_PROSE_RE = re.compile(r"[\n\r]|^\s*(?:see|refer|page|null|none|n/?a)\b", re.I)
_PAGE_MARKER_RE = re.compile(
    r"^-{3,}\s*Page\s+(\d+)\s*-{3,}\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_ENGLISH_PAREN_RE = re.compile(r"\s*\((?:[^)\u0900-\u097F]*[A-Za-z][^)]*)\)\s*")
_HAS_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HAS_LATIN_WORD_RE = re.compile(r"[A-Za-z]{3,}")

class MetadataService:
    def __init__(
        self,
        settings: Optional[Settings] = None,
        claude: Optional[ClaudeService] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.claude = claude or ClaudeService(self.settings)
        self.hierarchy = get_department_hierarchy(self.settings)

    def _usage_bucket(self) -> dict[str, Any]:
        return {
            "input_tokens": 0,
            "output_tokens": 0,
            "api_calls": 0,
            "estimated_cost_usd": 0.0,
            "vision_rechecks": 0,
        }

    def _accumulate(self, usage: dict[str, Any], result: Any) -> None:
        usage["input_tokens"] += result.input_tokens
        usage["output_tokens"] += result.output_tokens
        usage["api_calls"] += 1
        usage["estimated_cost_usd"] += self.claude.estimate_cost(
            result.input_tokens, result.output_tokens
        )

    @staticmethod
    def normalize_digits(text: str) -> str:
        return text.translate(_DIGIT_TRANS)

    @staticmethod
    def _clean_str(value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            text = str(value).strip()
        elif isinstance(value, str):
            text = value.strip()
        else:
            return None
        if not text or text.lower() in {"null", "none", "n/a", "na", "-", "—", "unknown"}:
            return None
        return text

    @classmethod
    def _strip_english_parentheticals(cls, text: str) -> str:
        cleaned = _ENGLISH_PAREN_RE.sub(" ", text)
        return re.sub(r"\s{2,}", " ", cleaned).strip(" ,;/-")

    @classmethod
    def _validate_year(cls, value: Any) -> Optional[str]:
        text = cls._clean_str(value)
        if not text:
            return None
        text = cls.normalize_digits(text)
        compact = re.sub(r"\s+", "", text).replace("–", "-").replace("/", "-")

        if _YEAR_SINGLE_RE.match(compact):
            return compact

        m = _YEAR_FY_RE.match(compact)
        if not m:
            # Try to salvage FY fragments like 2017-18
            m2 = re.fullmatch(
                r"((?:19|20)\d{2})\s*[-–/]\s*((?:19|20)\d{2}|\d{2})",
                compact,
            )
            if not m2:
                return None
            start, end = m2.group(1), m2.group(2)
        else:
            parts = re.split(r"[-–/]", compact)
            start, end = parts[0], parts[1]

        if len(end) == 2:
            # Expand 2017-18 → 2017-2018
            century = start[:2]
            end_full = century + end
            # Prefer full form when end looks like next year
            if int(end_full) in {int(start), int(start) + 1} or int(end) == (int(start) + 1) % 100:
                return f"{start}-{end_full}"
            return f"{start}-{end_full}"
        return f"{start}-{end}"

    @classmethod
    def _validate_identifier(cls, value: Any, *, field: str) -> Optional[str]:
        text = cls._clean_str(value)
        if not text:
            return None
        text = cls.normalize_digits(text)
        if len(text) > 80:
            return None
        if _ID_PROSE_RE.search(text):
            return None
        if text.count(" ") > 4:
            return None
        if not re.search(r"[\d]", text):
            # After digit normalization, require ASCII digit
            return None
        if "[UNREADABLE]" in text or text.count("[?]") >= 2:
            return None
        return text

    @classmethod
    def strip_internal(cls, data: dict[str, Any]) -> dict[str, Any]:
        return {
            k: v
            for k, v in data.items()
            if k not in INTERNAL_KEYS and not str(k).startswith("_")
        }

    @staticmethod
    def _looks_like_department(text: str) -> bool:
        lower = text.lower()
        return any(
            token in lower
            for token in (
                "department",
                "section",
                "wing",
                "cell",
                "branch",
                "desk",
                "विभाग",
                "शाखा",
            )
        )

    def _dedupe_department_fields(self, data: dict[str, Any]) -> dict[str, Any]:
        """Enforce hierarchy: no org+dept concat; no duplicate Sub Department."""
        dept = self._clean_str(data.get("Department Name"))
        sub = self._clean_str(data.get("Sub Department Name"))

        if dept:
            # Prefer English dept inside parentheses when model mixed scripts:
            # "नगरपरिषद (Town Planning Department)" → Town Planning Department
            if "(" in dept and ")" in dept:
                inner = dept[dept.rfind("(") + 1 : dept.rfind(")")].strip()
                outer = dept[: dept.rfind("(")].strip(" ,;-")
                if inner and (
                    self._looks_like_department(inner)
                    or (_HAS_LATIN_WORD_RE.search(inner) and _HAS_DEVANAGARI_RE.search(outer))
                    or len(inner) < len(outer)
                ):
                    dept = inner
            dept = self._strip_english_parentheticals(dept)
            # Comma-concatenated org + dept (Marathi or English)
            if "," in dept and (
                "महानगरपालिका" in dept
                or "municipal" in dept.lower()
                or "corporation" in dept.lower()
            ):
                parts = [p.strip() for p in dept.split(",") if p.strip()]
                dept_parts = [p for p in parts if self._looks_like_department(p)]
                if dept_parts:
                    dept = dept_parts[-1]

        if sub:
            # If sub is "Town Planning Department" duplicated, or Marathi+English mix
            if "(" in sub and ")" in sub:
                inner = sub[sub.rfind("(") + 1 : sub.rfind(")")].strip()
                if inner and _HAS_LATIN_WORD_RE.search(inner):
                    sub = inner
            sub = self._strip_english_parentheticals(sub)

        if dept and sub:
            dept_n = re.sub(r"\s+", "", dept).lower()
            sub_n = re.sub(r"\s+", "", sub).lower()
            if dept_n == sub_n or dept_n in sub_n or sub_n in dept_n:
                sub = None

        if self.hierarchy.get("never_duplicate_department_in_sub_department", True):
            if dept and sub and dept.strip().lower() == sub.strip().lower():
                sub = None

        data["Department Name"] = dept
        data["Sub Department Name"] = sub
        return data

    @classmethod
    def _clean_keyword_list(cls, value: Any, *, max_items: int) -> Optional[str]:
        text = cls._clean_str(value)
        if not text:
            return None
        parts = [p.strip(" ,;") for p in re.split(r"[,،]", text) if p.strip(" ,;")]
        seen: set[str] = set()
        out: list[str] = []
        for part in parts:
            if len(part) < 2:
                continue
            if part.count("[?") >= 2 or part == "[UNREADABLE]":
                continue
            if re.fullmatch(r"[\W_]+", part):
                continue
            # Metadata must be English — drop Devanagari-only tokens
            if _HAS_DEVANAGARI_RE.search(part) and not _HAS_LATIN_WORD_RE.search(part):
                continue
            # Prefer Latin form if mixed: keep stripped English
            if _HAS_DEVANAGARI_RE.search(part) and _HAS_LATIN_WORD_RE.search(part):
                part = cls._strip_english_parentheticals(part)
                # If still mostly Devanagari after strip, skip
                if _HAS_DEVANAGARI_RE.search(part) and not _HAS_LATIN_WORD_RE.search(part):
                    continue
            key = re.sub(r"\s+", "", part).lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(part)
            if len(out) >= max_items:
                break
        return ", ".join(out) if out else None
    def _apply_identifier_bucket(self, data: dict[str, Any]) -> dict[str, Any]:
        """Ensure File No is not filled from non-administrative identifier types."""
        bucket = data.get("_identifier_bucket")
        if not isinstance(bucket, dict):
            return data

        admin = self._clean_str(bucket.get("administrative_file_number"))
        file_no = self._clean_str(data.get("File No"))

        # If model set File No equal to a non-admin id from the bucket, clear it
        for key, id_type in (
            ("registration_document_number", "registration"),
            ("receipt_number", "receipt"),
            ("survey_number", "survey"),
            ("outward_number", "outward"),
            ("inward_number", "inward"),
            ("reference_number", "reference"),
            ("application_number", "application"),
            ("resolution_number", "resolution"),
            ("grn", "grn"),
        ):
            other = self._clean_str(bucket.get(key))
            if file_no and other and self.normalize_digits(file_no) == self.normalize_digits(other):
                logger.info("Clearing File No that matched %s identifier", id_type)
                data["File No"] = None
                file_no = None

        # Prefer explicit administrative_file_number when File No empty
        if not file_no and admin:
            data["File No"] = admin

        # RECORD NO only from record_number bucket when present and current empty/conflict
        record = self._clean_str(bucket.get("record_number"))
        if record and not self._clean_str(data.get("RECORD NO")):
            data["RECORD NO"] = record

        return data

    def apply_evidence_gates(self, data: dict[str, Any]) -> dict[str, Any]:
        evidence = data.get("_evidence")
        if not isinstance(evidence, dict):
            return data

        for field in STRICT_IDENTIFIER_FIELDS:
            meta = evidence.get(field)
            if not isinstance(meta, dict):
                continue
            conf = str(meta.get("confidence") or "").lower()
            note = str(meta.get("note") or meta.get("evidence_type") or "").lower()
            needs = bool(meta.get("needs_review"))
            if conf == "low" or needs or "conflict" in note or "contradict" in note:
                data[field] = None
                continue
            source_page = meta.get("source_page")
            pages = meta.get("pages")
            if conf == "medium" and source_page in (None, "", 0) and (not pages):
                data[field] = None
        return data

    def validate_public_fields(self, data: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in PUBLIC_FIELDS:
            raw = data.get(key)
            if key == "Page No":
                if isinstance(raw, int):
                    out[key] = raw
                elif isinstance(raw, str) and raw.strip().isdigit():
                    out[key] = int(raw.strip())
                else:
                    out[key] = None
                continue

            if key == "Year":
                out[key] = self._validate_year(raw)
                continue

            if key in STRICT_IDENTIFIER_FIELDS:
                out[key] = self._validate_identifier(raw, field=key)
                continue

            if key == "Keyword":
                out[key] = self._clean_keyword_list(raw, max_items=5)
                continue

            if key == "additional key words":
                out[key] = self._clean_keyword_list(raw, max_items=10)
                continue

            if key == "Category Name":
                cat = self._clean_str(raw)
                if cat:
                    cat = self._strip_english_parentheticals(cat)
                    # Soft length guard — avoid runaway compound categories
                    if len(cat) > 80:
                        cat = cat[:80].rstrip(" ,;/-")
                out[key] = cat
                continue

            if key in {"Department Name", "Sub Department Name"}:
                cleaned = self._clean_str(raw)
                out[key] = self._strip_english_parentheticals(cleaned) if cleaned else None
                continue

            out[key] = self._clean_str(raw)

        # Remove keyword overlaps from additional
        if out.get("Keyword") and out.get("additional key words"):
            primary = {
                re.sub(r"\s+", "", p).lower()
                for p in out["Keyword"].split(",")
            }
            extras = []
            for p in out["additional key words"].split(","):
                item = p.strip()
                if re.sub(r"\s+", "", item).lower() not in primary:
                    extras.append(item)
            out["additional key words"] = ", ".join(extras) if extras else None

        return out

    def _normalize(
        self,
        data: dict[str, Any],
        *,
        file_name: str,
        folder_name: Optional[str],
        page_count: int,
    ) -> MetadataRecord:
        working = dict(data)
        working = self._apply_identifier_bucket(working)
        working = self.apply_evidence_gates(working)
        working = self._dedupe_department_fields(working)
        public = self.validate_public_fields(self.strip_internal(working))
        # Re-run dept dedupe after validation cleans
        public = self._dedupe_department_fields(public)
        record = MetadataRecord.model_validate(public)
        record.file_name = file_name
        record.folder_name = folder_name
        record.page_no = page_count
        return record

    @staticmethod
    def _page_excerpts(ocr_text: str, page_numbers: list[int], *, max_chars: int = 4000) -> str:
        if not page_numbers:
            return ""
        wanted = set(page_numbers)
        parts: list[str] = []
        current: Optional[int] = None
        buf: list[str] = []

        def flush() -> None:
            nonlocal buf, current
            if current in wanted and buf:
                body = "\n".join(buf).strip()
                if body:
                    parts.append(f"----- Page {current} -----\n{body}")
            buf = []

        for line in ocr_text.splitlines():
            m = _PAGE_MARKER_RE.match(line.strip())
            if m:
                flush()
                current = int(m.group(1))
                continue
            if current is not None:
                buf.append(line)
        flush()

        text = "\n\n".join(parts)
        if len(text) > max_chars:
            return text[:max_chars] + "\n…[truncated]"
        return text

    def _select_recheck_pages(
        self,
        data: dict[str, Any],
        *,
        page_count: int,
        max_pages: int,
        page_profiles: Optional[list[dict[str, Any]]] = None,
    ) -> tuple[list[str], list[int]]:
        unclear_raw = data.get("_unclear_fields") or []
        unclear = [
            f for f in unclear_raw if isinstance(f, str) and f in CRITICAL_RECHECK_FIELDS
        ]

        evidence = data.get("_evidence") if isinstance(data.get("_evidence"), dict) else {}
        for field in CRITICAL_RECHECK_FIELDS:
            if field in unclear:
                continue
            meta = evidence.get(field) if isinstance(evidence, dict) else None
            conf = ""
            needs = False
            if isinstance(meta, dict):
                conf = str(meta.get("confidence") or "").lower()
                needs = bool(meta.get("needs_review"))
            value = data.get(field)
            if needs or conf == "low" or (
                value in (None, "", "null") and conf in {"low", "medium"}
            ):
                unclear.append(field)

        if not unclear:
            return [], []

        pages: list[int] = []
        for p in data.get("_recheck_pages") or []:
            try:
                n = int(p)
            except (TypeError, ValueError):
                continue
            if 1 <= n <= page_count and n not in pages:
                pages.append(n)

        for p in data.get("_primary_pages") or []:
            try:
                n = int(p)
            except (TypeError, ValueError):
                continue
            if 1 <= n <= page_count and n not in pages:
                pages.append(n)

        if page_profiles:
            for n in primary_signal_pages(page_profiles):
                if 1 <= n <= page_count and n not in pages:
                    pages.append(n)

        if not pages and isinstance(evidence, dict):
            for field in unclear:
                meta = evidence.get(field)
                if not isinstance(meta, dict):
                    continue
                src = meta.get("source_page")
                try:
                    if src is not None:
                        n = int(src)
                        if 1 <= n <= page_count and n not in pages:
                            pages.append(n)
                except (TypeError, ValueError):
                    pass
                for p in meta.get("pages") or []:
                    try:
                        n = int(p)
                    except (TypeError, ValueError):
                        continue
                    if 1 <= n <= page_count and n not in pages:
                        pages.append(n)

        if not pages:
            pages = [1] if page_count >= 1 else []

        return unclear, pages[: max(0, max_pages)]

    def _merge_recheck(
        self,
        draft: dict[str, Any],
        updated: dict[str, Any],
        *,
        unclear_fields: list[str],
    ) -> dict[str, Any]:
        merged = dict(draft)
        for field in unclear_fields:
            if field not in PUBLIC_FIELDS or field in {"Folder Name", "FILE NAME", "Page No"}:
                continue
            if field not in updated:
                continue
            new_val = updated.get(field)
            if new_val is not None and self._clean_str(new_val) is not None:
                merged[field] = new_val
            elif field in STRICT_IDENTIFIER_FIELDS:
                ev = draft.get("_evidence") if isinstance(draft.get("_evidence"), dict) else {}
                meta = ev.get(field) if isinstance(ev, dict) else None
                conf = (
                    str((meta or {}).get("confidence") or "").lower()
                    if isinstance(meta, dict)
                    else ""
                )
                if conf in {"low", "medium", ""}:
                    merged[field] = None

        if isinstance(updated.get("_evidence"), dict):
            base_ev = (
                dict(merged.get("_evidence") or {})
                if isinstance(merged.get("_evidence"), dict)
                else {}
            )
            for field, meta in updated["_evidence"].items():
                if field in unclear_fields or field in SOFT_FIELDS | STRICT_IDENTIFIER_FIELDS:
                    base_ev[field] = meta
            merged["_evidence"] = base_ev

        if isinstance(updated.get("_identifier_bucket"), dict):
            merged["_identifier_bucket"] = updated["_identifier_bucket"]

        merged["_unclear_fields"] = updated.get("_unclear_fields", [])
        merged["_recheck_pages"] = []
        return merged

    async def _vision_recheck(
        self,
        *,
        draft: dict[str, Any],
        ocr_text: str,
        page_count: int,
        pdf_path: Path,
        usage: dict[str, Any],
        page_profiles: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        max_pages = int(getattr(self.settings, "metadata_vision_recheck_max_pages", 3) or 0)
        if max_pages <= 0:
            return draft

        unclear, pages = self._select_recheck_pages(
            draft,
            page_count=page_count,
            max_pages=max_pages,
            page_profiles=page_profiles,
        )
        if not unclear or not pages:
            return draft

        try:
            from services.pdf_service import PDFService

            pdf = PDFService(self.settings)
            images: list[tuple[bytes, str]] = []
            for page_number in pages:
                page = next(
                    pdf.iter_pages(pdf_path, start_page=page_number, end_page=page_number),
                    None,
                )
                if page is None or page.is_blank:
                    continue
                images.append((page.image_bytes, page.media_type))
            if not images:
                return draft

            draft_public = self.validate_public_fields(
                self.strip_internal(self._dedupe_department_fields(dict(draft)))
            )
            profile_subset = []
            if page_profiles:
                wanted = set(pages)
                profile_subset = [
                    p for p in page_profiles if int(p.get("page_number") or 0) in wanted
                ]

            user = build_vision_recheck_user_prompt(
                draft_metadata=json.dumps(draft_public, ensure_ascii=False, indent=2),
                unclear_fields=unclear,
                page_numbers=pages[: len(images)],
                ocr_excerpts=self._page_excerpts(ocr_text, pages),
                page_profiles_json=compact_profiles_for_prompt(profile_subset),
            )
            result = await self.claude.analyze_with_images(
                system=VISION_RECHECK_SYSTEM_PROMPT,
                user_text=user,
                images=images,
            )
            self._accumulate(usage, result)
            usage["vision_rechecks"] = int(usage.get("vision_rechecks") or 0) + 1
            try:
                updated = extract_json_object(result.text)
            except ValueError:
                logger.warning("Vision re-check returned non-JSON; keeping draft metadata")
                return draft
            return self._merge_recheck(draft, updated, unclear_fields=unclear)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Vision re-check skipped: %s", exc)
            return draft

    async def extract(
        self,
        *,
        ocr_text: str,
        file_name: str,
        folder_name: Optional[str],
        page_count: int,
        pdf_path: Optional[Path | str] = None,
        page_profiles: Optional[list[dict[str, Any]]] = None,
    ) -> tuple[MetadataRecord, dict[str, Any]]:
        usage = self._usage_bucket()
        path = Path(pdf_path) if pdf_path else None
        profiles = page_profiles or []
        profiles_json = compact_profiles_for_prompt(profiles)
        hierarchy = self.hierarchy or None

        if len(ocr_text) <= DEFAULT_CHUNK_CHARS:
            user = build_metadata_user_prompt(
                ocr_text=ocr_text,
                file_name=file_name,
                folder_name=folder_name,
                page_count=page_count,
                page_profiles_json=profiles_json,
                hierarchy=hierarchy,
            )
            result = await self.claude.analyze_text(
                system=METADATA_SYSTEM_PROMPT,
                user_text=user,
            )
            self._accumulate(usage, result)
            data = extract_json_object(result.text)
        else:
            chunks = [
                ocr_text[i : i + DEFAULT_CHUNK_CHARS]
                for i in range(0, len(ocr_text), DEFAULT_CHUNK_CHARS)
            ]
            partials: list[dict[str, Any]] = []
            for idx, chunk in enumerate(chunks, start=1):
                user = build_chunk_summary_prompt(
                    chunk_index=idx,
                    total_chunks=len(chunks),
                    text=chunk,
                    page_profiles_json=profiles_json,
                )
                result = await self.claude.analyze_text(
                    system=METADATA_SYSTEM_PROMPT,
                    user_text=user,
                )
                self._accumulate(usage, result)
                try:
                    partials.append(extract_json_object(result.text))
                except ValueError:
                    partials.append({"notes": result.text[:2000], "chunk": idx})

            consolidate_user = build_consolidate_prompt(
                partials=json.dumps(partials, ensure_ascii=False, indent=2),
                file_name=file_name,
                folder_name=folder_name,
                page_count=page_count,
                page_profiles_json=profiles_json,
                hierarchy=hierarchy,
            )
            final = await self.claude.analyze_text(
                system=METADATA_SYSTEM_PROMPT,
                user_text=consolidate_user,
            )
            self._accumulate(usage, final)
            data = extract_json_object(final.text)

        # Prefer primary-signal pages when model omitted them
        if profiles and not data.get("_primary_pages"):
            data["_primary_pages"] = primary_signal_pages(profiles)

        if path is not None and path.exists():
            data = await self._vision_recheck(
                draft=data,
                ocr_text=ocr_text,
                page_count=page_count,
                pdf_path=path,
                usage=usage,
                page_profiles=profiles,
            )

        usage["estimated_cost_usd"] = round(float(usage["estimated_cost_usd"]), 8)
        return self._normalize(
            data, file_name=file_name, folder_name=folder_name, page_count=page_count
        ), usage
