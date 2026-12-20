"""API response schemas."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class MetadataRecord(BaseModel):
    """Exactly one metadata record per PDF — 11 required fields."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    department_name: Optional[str] = Field(default=None, alias="Department Name")
    sub_department_name: Optional[str] = Field(default=None, alias="Sub Department Name")
    folder_name: Optional[str] = Field(default=None, alias="Folder Name")
    file_name: Optional[str] = Field(default=None, alias="FILE NAME")
    file_no: Optional[str] = Field(default=None, alias="File No")
    keyword: Optional[str] = Field(default=None, alias="Keyword")
    year: Optional[str] = Field(default=None, alias="Year")
    additional_key_words: Optional[str] = Field(default=None, alias="additional key words")
    category_name: Optional[str] = Field(default=None, alias="Category Name")
    page_no: Optional[int] = Field(default=None, alias="Page No")
    record_no: Optional[str] = Field(default=None, alias="RECORD NO")

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "Department Name": self.department_name,
            "Sub Department Name": self.sub_department_name,
            "Folder Name": self.folder_name,
            "FILE NAME": self.file_name,
            "File No": self.file_no,
            "Keyword": self.keyword,
            "Year": self.year,
            "additional key words": self.additional_key_words,
            "Category Name": self.category_name,
            "Page No": self.page_no,
            "RECORD NO": self.record_no,
        }


class UploadAccepted(BaseModel):
    success: bool = True
    job_id: str
    status: str = "queued"
    message: str = "PDF processing started"


class StatusResponse(BaseModel):
    success: bool = True
    status: str
    stage: Optional[str] = None
    total_pages: Optional[int] = None
    processed_pages: Optional[int] = None
    progress: int = 0
    metadata: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    usage: Optional[dict[str, Any]] = None


class OCRResultResponse(BaseModel):
    success: bool = True
    job_id: str
    status: str
    total_pages: int = 0
    pages: list[dict[str, Any]] = Field(default_factory=list)
    full_text: str = ""
    error: Optional[str] = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"] = "ok"
    app: str = "claude-pdf-metadata"
    claude_configured: bool = False
