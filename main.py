"""FastAPI entrypoint — MetaFile PDF OCR + metadata API + UI."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config import get_settings
from routes import health_routes, jobs_routes, metadata_routes, ocr_routes
from services.pdf_service import PDFError
from services.processor import JobProcessor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger("claude-pdf-metadata")

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.uploads_dir
    settings.jobs_dir
    settings.results_dir

    processor = JobProcessor(settings)
    app.state.processor = processor
    await processor.start()
    logger.info(
        "Started on %s:%s model=%s",
        settings.app_host,
        settings.app_port,
        settings.claude_model,
    )
    yield
    await processor.stop()
    logger.info("Shutdown complete")


app = FastAPI(
    title="MetaFile — Claude PDF Metadata",
    description="PDF OCR and metadata extraction using Claude Vision.",
    version="2.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(PDFError)
async def pdf_error_handler(_: Request, exc: PDFError):
    return JSONResponse(status_code=400, content={"success": False, "detail": str(exc)})


app.include_router(health_routes.router, prefix="/api")
app.include_router(jobs_routes.router, prefix="/api")
app.include_router(metadata_routes.router, prefix="/api")
app.include_router(ocr_routes.router, prefix="/api")

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def ui_root():
    index = STATIC_DIR / "index.html"
    if index.exists():
        return FileResponse(index)
    return {
        "app": "metafile",
        "docs": "/docs",
        "health": "/api/health",
    }
