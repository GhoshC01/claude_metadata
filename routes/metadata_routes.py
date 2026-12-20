"""Metadata extraction API routes."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from config import get_settings
from routes.deps import get_processor, require_api_key
from schemas.response import StatusResponse, UploadAccepted
from services.job_service import JobService
from services.pdf_service import PDFError, validate_pdf

router = APIRouter(tags=["metadata"], dependencies=[Depends(require_api_key)])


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


@router.post("/metadata", response_model=UploadAccepted, status_code=202)
async def upload_for_metadata(
    file: UploadFile = File(...),
    folder_name: str | None = Form(default=None),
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
        mode="metadata",
        filename=filename,
        pdf_path=str(dest),
        page_count=page_count,
        folder_name=folder_name,
    )
    final_dir = settings.uploads_dir / job["job_id"]
    if not final_dir.exists():
        dest_dir.rename(final_dir)
        dest = final_dir / "original.pdf"
        jobs.update(job["job_id"], pdf_path=str(dest))

    await processor.enqueue(job["job_id"])
    return UploadAccepted(job_id=job["job_id"], status="queued", message="PDF processing started")


@router.get("/metadata/{job_id}", response_model=StatusResponse)
async def get_metadata_status(job_id: str):
    jobs = JobService()
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    status = job.get("status", "queued")
    if status == "completed":
        return StatusResponse(
            success=True,
            status="completed",
            progress=100,
            metadata=job.get("metadata"),
            usage=job.get("usage"),
        )

    return StatusResponse(
        success=True,
        status=status,
        stage=job.get("stage"),
        total_pages=job.get("total_pages"),
        processed_pages=job.get("processed_pages"),
        progress=int(job.get("progress") or 0),
        error=job.get("error"),
        usage=job.get("usage"),
    )


@router.post("/retry/{job_id}", response_model=UploadAccepted)
async def retry_job(job_id: str, processor=Depends(get_processor)):
    jobs = JobService()
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    pages = job.get("pages") or {}
    for key, page in list(pages.items()):
        if page.get("status") == "failed":
            pages.pop(key, None)

    jobs.update(
        job_id,
        status="queued",
        stage="queued",
        error=None,
        pages=pages,
    )
    await processor.enqueue(job_id)
    return UploadAccepted(job_id=job_id, status="queued", message="Job re-queued for processing")
