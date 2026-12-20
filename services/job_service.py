"""Local JSON job persistence with atomic writes and page checkpoints."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config import Settings, get_settings


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def read_json(path: Path) -> Optional[dict[str, Any]]:
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


class JobService:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def _job_path(self, job_id: str) -> Path:
        return self.settings.jobs_dir / f"{job_id}.json"

    def _result_path(self, job_id: str) -> Path:
        return self.settings.results_dir / f"{job_id}.json"

    def create_job(
        self,
        *,
        mode: str,
        filename: str,
        pdf_path: str,
        page_count: int,
        folder_name: Optional[str] = None,
    ) -> dict[str, Any]:
        job_id = str(uuid.uuid4())
        job = {
            "job_id": job_id,
            "mode": mode,  # metadata | ocr
            "status": "queued",
            "stage": "queued",
            "filename": filename,
            "folder_name": folder_name,
            "pdf_path": pdf_path,
            "total_pages": page_count,
            "processed_pages": 0,
            "progress": 0,
            "error": None,
            "pages": {},  # page_number(str) -> {text, status, tokens...}
            "metadata": None,
            "usage": {
                "input_tokens": 0,
                "output_tokens": 0,
                "api_calls": 0,
                "estimated_cost_usd": 0.0,
            },
            "created_at": utcnow_iso(),
            "updated_at": utcnow_iso(),
            "completed_at": None,
        }
        atomic_write_json(self._job_path(job_id), job)
        return job

    def get(self, job_id: str) -> Optional[dict[str, Any]]:
        return read_json(self._job_path(job_id))

    def save(self, job: dict[str, Any]) -> dict[str, Any]:
        job["updated_at"] = utcnow_iso()
        atomic_write_json(self._job_path(job["job_id"]), job)
        return job

    def update(self, job_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        job = self.get(job_id)
        if not job:
            return None
        job.update(fields)
        return self.save(job)

    def mark_page(
        self,
        job_id: str,
        page_number: int,
        *,
        text: str,
        status: str = "completed",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
        skipped: bool = False,
        error: Optional[str] = None,
        page_profile: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        job = self.get(job_id)
        if not job:
            return None
        pages = job.setdefault("pages", {})
        entry: dict[str, Any] = {
            "page_number": page_number,
            "text": text,
            "status": status,
            "skipped": skipped,
            "error": error,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
        }
        if page_profile is not None:
            # Internal classification — never part of Excel export fields
            entry["page_profile"] = page_profile
        pages[str(page_number)] = entry
        completed = sum(
            1
            for p in pages.values()
            if p.get("status") in {"completed", "skipped"}
        )
        job["processed_pages"] = completed
        total = max(1, int(job.get("total_pages") or 1))
        # OCR stage is 0-90%, metadata fills remaining
        if job.get("mode") == "ocr":
            job["progress"] = min(99, int(completed / total * 100))
        else:
            job["progress"] = min(90, int(completed / total * 90))
        usage = job.setdefault("usage", {})
        usage["input_tokens"] = int(usage.get("input_tokens") or 0) + input_tokens
        usage["output_tokens"] = int(usage.get("output_tokens") or 0) + output_tokens
        usage["api_calls"] = int(usage.get("api_calls") or 0) + (0 if skipped else 1)
        usage["estimated_cost_usd"] = round(
            float(usage.get("estimated_cost_usd") or 0.0) + cost_usd, 8
        )
        return self.save(job)

    def unfinished_pages(self, job: dict[str, Any]) -> list[int]:
        total = int(job.get("total_pages") or 0)
        pages = job.get("pages") or {}
        unfinished: list[int] = []
        for n in range(1, total + 1):
            entry = pages.get(str(n))
            if not entry or entry.get("status") not in {"completed", "skipped"}:
                unfinished.append(n)
        return unfinished

    def build_full_text(self, job: dict[str, Any]) -> str:
        pages = job.get("pages") or {}
        parts: list[str] = []
        for n in range(1, int(job.get("total_pages") or 0) + 1):
            entry = pages.get(str(n)) or {}
            text = (entry.get("text") or "").strip()
            if text and text != "[BLANK_PAGE]":
                parts.append(f"----- Page {n} -----\n{text}")
        return "\n\n".join(parts)

    def save_result(self, job_id: str, payload: dict[str, Any]) -> Path:
        path = self._result_path(job_id)
        atomic_write_json(path, payload)
        return path

    def list_recoverable_jobs(self) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        for path in sorted(self.settings.jobs_dir.glob("*.json")):
            job = read_json(path)
            if not job:
                continue
            if job.get("status") in {"queued", "processing"}:
                jobs.append(job)
        return jobs

    def list_jobs(self, status: Optional[str] = None) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        paths = sorted(self.settings.jobs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for path in paths:
            job = read_json(path)
            if not job:
                continue
            st = job.get("status")
            if status and status != "all":
                if status == "processing" and st not in {"queued", "processing"}:
                    continue
                if status == "completed" and st != "completed":
                    continue
                if status == "failed" and st != "failed":
                    continue
            jobs.append(self._public_job(job))
        return jobs

    def _public_job(self, job: dict[str, Any]) -> dict[str, Any]:
        return {
            "job_id": job.get("job_id"),
            "mode": job.get("mode"),
            "status": job.get("status"),
            "stage": job.get("stage"),
            "filename": job.get("filename"),
            "folder_name": job.get("folder_name"),
            "total_pages": job.get("total_pages"),
            "processed_pages": job.get("processed_pages"),
            "progress": job.get("progress"),
            "error": job.get("error"),
            "metadata": job.get("metadata"),
            "usage": job.get("usage"),
            "created_at": job.get("created_at"),
            "updated_at": job.get("updated_at"),
            "completed_at": job.get("completed_at"),
        }

    def delete_job(self, job_id: str) -> bool:
        job = self.get(job_id)
        if not job:
            return False
        self._job_path(job_id).unlink(missing_ok=True)
        self._result_path(job_id).unlink(missing_ok=True)
        pdf_path = job.get("pdf_path")
        if pdf_path:
            p = Path(pdf_path)
            try:
                p.unlink(missing_ok=True)
                parent = p.parent
                if parent.exists() and parent != self.settings.uploads_dir:
                    try:
                        next(parent.iterdir())
                    except StopIteration:
                        parent.rmdir()
            except OSError:
                pass
        return True
