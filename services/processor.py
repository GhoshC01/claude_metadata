"""Background job processor: page OCR + optional metadata."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

from config import Settings, get_settings
from prompts.ocr_prompt import OCR_SYSTEM_PROMPT, build_ocr_user_prompt
from services.claude_service import ClaudeService
from services.job_service import JobService
from services.metadata_service import MetadataService
from services.page_profile import (
    collect_profiles_from_job,
    empty_page_profile,
    parse_ocr_response,
)
from services.pdf_service import PDFService

logger = logging.getLogger(__name__)


class JobProcessor:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.jobs = JobService(self.settings)
        self.pdf = PDFService(self.settings)
        self.claude = ClaudeService(self.settings)
        self.metadata = MetadataService(self.settings, self.claude)
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._workers: list[asyncio.Task] = []
        self._started = False

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        for i in range(max(1, self.settings.max_concurrent_jobs)):
            self._workers.append(asyncio.create_task(self._worker_loop(i), name=f"job-worker-{i}"))
        # Recover unfinished jobs after restart
        for job in self.jobs.list_recoverable_jobs():
            logger.info("Recovering job %s status=%s", job["job_id"], job.get("status"))
            await self.queue.put(job["job_id"])

    async def stop(self) -> None:
        for task in self._workers:
            task.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()
        await self.claude.close()
        self._started = False

    async def enqueue(self, job_id: str) -> None:
        await self.queue.put(job_id)

    async def _worker_loop(self, worker_id: int) -> None:
        logger.info("Job worker %s started", worker_id)
        while True:
            job_id = await self.queue.get()
            try:
                await self.process_job(job_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Job %s failed", job_id)
                self.jobs.update(job_id, status="failed", stage="error", error=str(exc), progress=100)
            finally:
                self.queue.task_done()

    async def process_job(self, job_id: str) -> None:
        job = self.jobs.get(job_id)
        if not job:
            logger.error("Job not found: %s", job_id)
            return
        if job.get("status") == "completed":
            return

        self.jobs.update(job_id, status="processing", stage="ocr", error=None)
        pdf_path = Path(job["pdf_path"])
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF missing for job {job_id}")

        unfinished = self.jobs.unfinished_pages(job)
        total = int(job["total_pages"])

        # Bounded concurrency over unfinished pages only
        sem = asyncio.Semaphore(self.settings.max_concurrent_pages)

        async def _ocr_one(page_number: int) -> None:
            async with sem:
                # Re-check checkpoint (another worker shouldn't exist; still safe)
                current = self.jobs.get(job_id) or {}
                existing = (current.get("pages") or {}).get(str(page_number))
                if existing and existing.get("status") in {"completed", "skipped"}:
                    return

                page = next(
                    self.pdf.iter_pages(pdf_path, start_page=page_number, end_page=page_number),
                    None,
                )
                if page is None:
                    self.jobs.mark_page(
                        job_id,
                        page_number,
                        text="",
                        status="failed",
                        error="Page render failed",
                    )
                    return

                if page.is_blank:
                    blank_profile = empty_page_profile(page_number)
                    blank_profile["document_type"] = "blank"
                    blank_profile["document_role"] = "blank"
                    self.jobs.mark_page(
                        job_id,
                        page_number,
                        text="[BLANK_PAGE]",
                        status="skipped",
                        skipped=True,
                        page_profile=blank_profile,
                    )
                    return

                try:
                    result = await self.claude.ocr_page_image(
                        image_bytes=page.image_bytes,
                        media_type=page.media_type,
                        system=OCR_SYSTEM_PROMPT,
                        user_text=build_ocr_user_prompt(page_number, total),
                    )
                    text, page_profile = parse_ocr_response(
                        result.text.strip(), page_number=page_number
                    )
                    cost = self.claude.estimate_cost(result.input_tokens, result.output_tokens)
                    self.jobs.mark_page(
                        job_id,
                        page_number,
                        text=text,
                        status="completed",
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                        cost_usd=cost,
                        page_profile=page_profile,
                    )
                except Exception as exc:  # noqa: BLE001
                    self.jobs.mark_page(
                        job_id,
                        page_number,
                        text="",
                        status="failed",
                        error=str(exc),
                    )
                finally:
                    # Release page image memory reference
                    del page

        # Process unfinished pages in small waves
        wave = list(unfinished)
        batch_size = max(1, self.settings.max_concurrent_pages)
        for i in range(0, len(wave), batch_size):
            batch = wave[i : i + batch_size]
            await asyncio.gather(*[_ocr_one(n) for n in batch])

        job = self.jobs.get(job_id)
        if not job:
            return

        failed_pages = [
            p
            for p in (job.get("pages") or {}).values()
            if p.get("status") == "failed"
        ]
        if failed_pages and len(failed_pages) == total:
            sample_err = next(
                (p.get("error") for p in failed_pages if p.get("error")),
                "All pages failed OCR",
            )
            self.jobs.update(
                job_id,
                status="failed",
                stage="ocr",
                error=sample_err,
                progress=100,
            )
            return

        full_text = self.jobs.build_full_text(job)
        mode = job.get("mode") or "metadata"

        if mode == "ocr":
            payload = {
                "job_id": job_id,
                "status": "completed",
                "full_text": full_text,
                "pages": [
                    (job.get("pages") or {}).get(str(n), {})
                    for n in range(1, total + 1)
                ],
            }
            if self.settings.keep_ocr_results:
                self.jobs.save_result(job_id, payload)
            from services.job_service import utcnow_iso

            self.jobs.update(
                job_id,
                status="completed",
                stage="done",
                progress=100,
                completed_at=utcnow_iso(),
            )
            return

        # Metadata extraction on complete OCR + page profiles; selective vision re-check
        self.jobs.update(job_id, status="processing", stage="metadata", progress=92)
        page_profiles = collect_profiles_from_job(job)
        record, meta_usage = await self.metadata.extract(
            ocr_text=full_text,
            file_name=job.get("filename") or "",
            folder_name=job.get("folder_name"),
            page_count=total,
            pdf_path=pdf_path,
            page_profiles=page_profiles,
        )
        job = self.jobs.get(job_id) or job
        usage = job.setdefault("usage", {})
        usage["input_tokens"] = int(usage.get("input_tokens") or 0) + int(meta_usage["input_tokens"])
        usage["output_tokens"] = int(usage.get("output_tokens") or 0) + int(meta_usage["output_tokens"])
        usage["api_calls"] = int(usage.get("api_calls") or 0) + int(meta_usage["api_calls"])
        usage["estimated_cost_usd"] = round(
            float(usage.get("estimated_cost_usd") or 0.0)
            + float(meta_usage["estimated_cost_usd"]),
            8,
        )

        metadata = record.to_api_dict()
        result_payload = {
            "job_id": job_id,
            "status": "completed",
            "metadata": metadata,
            "full_text": full_text if self.settings.keep_ocr_results else None,
            "usage": usage,
        }
        self.jobs.save_result(job_id, result_payload)

        from services.job_service import utcnow_iso

        self.jobs.update(
            job_id,
            status="completed",
            stage="done",
            progress=100,
            metadata=metadata,
            usage=usage,
            completed_at=utcnow_iso(),
        )

        if not self.settings.keep_uploaded_pdf:
            try:
                pdf_path.unlink(missing_ok=True)
            except OSError:
                pass
