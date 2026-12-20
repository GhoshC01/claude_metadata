"""Job list / update / delete for MetaFile UI."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from routes.deps import require_api_key
from schemas.response import MetadataRecord
from services.job_service import JobService


router = APIRouter(tags=["jobs"], dependencies=[Depends(require_api_key)])

META_KEYS = [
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
]


class MetadataUpdate(BaseModel):
    metadata: dict[str, Any] = Field(default_factory=dict)


@router.get("/auth/verify")
async def verify_auth():
    return {"success": True, "authenticated": True}


@router.get("/jobs")
async def list_jobs(status: Optional[str] = Query(default="all")):
    jobs = JobService().list_jobs(status=status)
    inbox = sum(1 for j in jobs if j.get("status") in {"queued", "processing"})
    return {
        "success": True,
        "jobs": jobs,
        "counts": {
            "all": len(jobs),
            "processing": sum(1 for j in jobs if j.get("status") in {"queued", "processing"}),
            "completed": sum(1 for j in jobs if j.get("status") == "completed"),
            "failed": sum(1 for j in jobs if j.get("status") == "failed"),
            "inbox": inbox,
            "inbox_max": 15,
        },
    }


@router.put("/metadata/{job_id}")
async def update_metadata(job_id: str, body: MetadataUpdate):
    jobs = JobService()
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Only completed jobs can be edited")

    cleaned: dict[str, Any] = {}
    for key in META_KEYS:
        val = body.metadata.get(key)
        if key == "Page No":
            if val in (None, ""):
                cleaned[key] = job.get("total_pages")
            else:
                try:
                    cleaned[key] = int(val)
                except (TypeError, ValueError):
                    cleaned[key] = job.get("total_pages")
        else:
            cleaned[key] = None if val in (None, "") else str(val)

    # Validate shape
    record = MetadataRecord.model_validate(cleaned)
    metadata = record.to_api_dict()
    jobs.update(job_id, metadata=metadata)
    result_path = jobs._result_path(job_id)
    if result_path.exists():
        from services.job_service import read_json, atomic_write_json

        payload = read_json(result_path) or {}
        payload["metadata"] = metadata
        atomic_write_json(result_path, payload)
    return {"success": True, "job_id": job_id, "metadata": metadata}


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str):
    ok = JobService().delete_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"success": True, "job_id": job_id}


class DeleteJobsBody(BaseModel):
    job_ids: list[str] = Field(default_factory=list)


@router.post("/jobs/delete-bulk")
async def delete_jobs_bulk(body: DeleteJobsBody):
    """Delete many jobs (any status). Used by All files / Excel UI."""
    jobs = JobService()
    deleted: list[str] = []
    missing: list[str] = []
    for job_id in body.job_ids:
        if not job_id:
            continue
        if jobs.delete_job(job_id):
            deleted.append(job_id)
        else:
            missing.append(job_id)
    return {
        "success": True,
        "deleted": deleted,
        "missing": missing,
        "deleted_count": len(deleted),
    }
