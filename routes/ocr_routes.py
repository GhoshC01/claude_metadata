"""OCR-only API routes."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from config import get_settings
from routes.deps import get_processor, require_api_key
from schemas.response import OCRResultResponse, UploadAccepted
from services.job_service import JobService
from services.pdf_service import PDFError, validate_pdf

router = APIRouter(tags=["ocr"], dependencies=[Depends(require_api_key)])


def _safe_filename(name: str) -> str:
    base = Path(name or "document.pdf").name
    base = re.sub(r"[^\w.\- ()\u0900-\u097F]+", "_", base, flags=re.UNICODE)
    if not base.lower().endswith(".pdf"):
        base = f"{base}.pdf"
    return base[:180]


def _save_upload(upload: UploadFile, dest: Path, max_bytes: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with dest.open("wb") as handle:
        while True:
            chunk = upload.file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                handle.close()
                dest.unlink(missing_ok=True)
                raise PDFError("Upload exceeds configured max size")
            handle.write(chunk)


@router.post("/ocr", response_model=UploadAccepted, status_code=202)
async def upload_for_ocr(
    file: UploadFile = File(...),
    processor=Depends(get_processor),
):
    settings = get_settings()
    jobs = JobService(settings)
    if not file.filename:
        raise PDFError("Filename is required")

    filename = _safe_filename(file.filename)
    temp_id = str(uuid.uuid4())
    dest_dir = settings.uploads_dir / temp_id
    dest = dest_dir / "original.pdf"
    _save_upload(file, dest, settings.max_upload_bytes)

    try:
        page_count = validate_pdf(
            dest,
            max_bytes=settings.max_upload_bytes,
            max_pages=settings.max_pages,
        )
    except PDFError:
        dest.unlink(missing_ok=True)
        try:
            dest_dir.rmdir()
        except OSError:
            pass
        raise

    job = jobs.create_job(
        mode="ocr",
        filename=filename,
        pdf_path=str(dest),
        page_count=page_count,
    )
    final_dir = settings.uploads_dir / job["job_id"]
    if not final_dir.exists():
        dest_dir.rename(final_dir)
        dest = final_dir / "original.pdf"
        jobs.update(job["job_id"], pdf_path=str(dest))

    await processor.enqueue(job["job_id"])
    return UploadAccepted(job_id=job["job_id"], status="queued", message="PDF OCR started")


@router.get("/ocr/{job_id}", response_model=OCRResultResponse)
async def get_ocr_result(job_id: str):
    jobs = JobService()
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    pages = [
        (job.get("pages") or {}).get(str(n), {"page_number": n, "text": "", "status": "pending"})
        for n in range(1, int(job.get("total_pages") or 0) + 1)
    ]
    return OCRResultResponse(
        success=True,
        job_id=job_id,
        status=job.get("status", "queued"),
        total_pages=int(job.get("total_pages") or 0),
        pages=pages,
        full_text=jobs.build_full_text(job) if job.get("status") == "completed" else "",
        error=job.get("error"),
    )
