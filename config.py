"""Application settings from environment variables."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_HIERARCHY_PATH = BASE_DIR / "config" / "department_hierarchy.json"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    anthropic_api_key: str = ""
    claude_model: str = "claude-sonnet-4-6"

    app_host: str = "127.0.0.1"
    app_port: int = 5007

    pdf_dpi: int = 200
    max_upload_size_mb: int = 500
    max_concurrent_pages: int = 2
    max_concurrent_jobs: int = 1
    max_retries: int = 3
    api_timeout: int = 300

    # Protects this API (not the Claude key)
    api_key: str = ""

    ocr_max_tokens: int = 8192
    metadata_max_tokens: int = 4096
    max_pages: int = 5000
    # Vision re-check of unclear critical fields (0 disables)
    metadata_vision_recheck_max_pages: int = 3

    # Path to department hierarchy mapping JSON (roles → public fields)
    department_hierarchy_path: str = str(DEFAULT_HIERARCHY_PATH)

    # Pricing USD per million tokens (configurable)
    price_input_per_mtok: float = 3.0
    price_output_per_mtok: float = 15.0

    # Retention
    keep_uploaded_pdf: bool = True
    keep_ocr_results: bool = True

    # Storage
    storage_dir: Path = Field(default_factory=lambda: BASE_DIR / "storage")

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def uploads_dir(self) -> Path:
        path = self.storage_dir / "uploads"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def jobs_dir(self) -> Path:
        path = self.storage_dir / "jobs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def results_dir(self) -> Path:
        path = self.storage_dir / "results"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def load_department_hierarchy(self) -> dict[str, Any]:
        path = Path(self.department_hierarchy_path or DEFAULT_HIERARCHY_PATH)
        if not path.is_absolute():
            path = BASE_DIR / path
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}


@lru_cache
def get_settings() -> Settings:
    return Settings()


def get_department_hierarchy(settings: Optional[Settings] = None) -> dict[str, Any]:
    return (settings or get_settings()).load_department_hierarchy()
