"""PDF validation and page-by-page rendering with PyMuPDF."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

import fitz
from PIL import Image

from config import Settings, get_settings


class PDFError(ValueError):
    pass


@dataclass
class PageRender:
    page_number: int
    image_bytes: bytes
    media_type: str = "image/jpeg"
    width: int = 0
    height: int = 0
    is_blank: bool = False


def validate_pdf(path: Path, *, max_bytes: int, max_pages: int) -> int:
    if not path.exists() or path.stat().st_size <= 0:
        raise PDFError("PDF file is missing or empty")
    if path.stat().st_size > max_bytes:
        raise PDFError(f"PDF exceeds max size ({max_bytes} bytes)")

    with path.open("rb") as handle:
        if not handle.read(5).startswith(b"%PDF"):
            raise PDFError("File is not a valid PDF")

    try:
        doc = fitz.open(path)
    except Exception as exc:  # noqa: BLE001
        raise PDFError(f"Unable to open PDF: {exc}") from exc

    try:
        if doc.is_encrypted and not doc.authenticate(""):
            raise PDFError("Password-protected PDFs are not supported")
        pages = doc.page_count
        if pages < 1:
            raise PDFError("PDF has no pages")
        if pages > max_pages:
            raise PDFError(f"PDF has {pages} pages; max allowed is {max_pages}")
        return pages
    finally:
        doc.close()


def _is_mostly_blank(image: Image.Image, threshold: float = 0.995) -> bool:
    """Heuristic blank detection — near-white pages."""
    gray = image.convert("L").resize((64, 64))
    hist = gray.histogram()
    near_white = sum(hist[240:])
    return (near_white / max(1, sum(hist))) >= threshold


class PDFService:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def iter_pages(
        self,
        path: Path,
        *,
        dpi: Optional[int] = None,
        start_page: int = 1,
        end_page: Optional[int] = None,
    ) -> Iterator[PageRender]:
        dpi = dpi or self.settings.pdf_dpi
        doc = fitz.open(path)
        try:
            total = doc.page_count
            first = max(1, start_page)
            last = min(total, end_page or total)
            zoom = dpi / 72.0
            matrix = fitz.Matrix(zoom, zoom)

            for idx in range(first - 1, last):
                page = doc.load_page(idx)
                pix = page.get_pixmap(matrix=matrix, alpha=False)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                blank = _is_mostly_blank(image)

                buf = io.BytesIO()
                image.save(buf, format="JPEG", quality=92, optimize=True)
                raw = buf.getvalue()

                yield PageRender(
                    page_number=idx + 1,
                    image_bytes=raw,
                    media_type="image/jpeg",
                    width=image.width,
                    height=image.height,
                    is_blank=blank,
                )
                del pix, image, raw, buf
        finally:
            doc.close()
