"""Unit tests — no live Claude API calls."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from schemas.response import MetadataRecord
from services.claude_service import extract_json_object
from services.job_service import JobService, atomic_write_json


def test_extract_json_plain():
    data = extract_json_object('{"Department Name": "महसूल", "Year": "2020"}')
    assert data["Department Name"] == "महसूल"
    assert data["Year"] == "2020"


def test_extract_json_fenced():
    raw = """```json
{"File No": "ABC/12", "Page No": 3}
```"""
    data = extract_json_object(raw)
    assert data["File No"] == "ABC/12"


def test_metadata_record_aliases():
    record = MetadataRecord.model_validate(
        {
            "Department Name": "Test Dept",
            "FILE NAME": "a.pdf",
            "Page No": 5,
            "Keyword": "a, b, c",
        }
    )
    api = record.to_api_dict()
    assert api["Department Name"] == "Test Dept"
    assert api["FILE NAME"] == "a.pdf"
    assert api["Page No"] == 5
    assert api["RECORD NO"] is None


def test_atomic_job_checkpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from config import Settings

    settings = Settings(
        anthropic_api_key="x",
        storage_dir=tmp_path,
    )
    jobs = JobService(settings)
    job = jobs.create_job(
        mode="metadata",
        filename="doc.pdf",
        pdf_path=str(tmp_path / "doc.pdf"),
        page_count=3,
        folder_name="FolderA",
    )
    jobs.mark_page(job["job_id"], 1, text="hello", status="completed", input_tokens=10, output_tokens=5)
    loaded = jobs.get(job["job_id"])
    assert loaded is not None
    assert loaded["processed_pages"] == 1
    assert "1" in loaded["pages"]
    assert jobs.unfinished_pages(loaded) == [2, 3]


def test_atomic_write(tmp_path: Path):
    path = tmp_path / "x.json"
    atomic_write_json(path, {"a": 1})
    assert json.loads(path.read_text())["a"] == 1
