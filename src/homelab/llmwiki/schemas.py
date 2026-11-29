from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class WikiPageStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class WikiSourceType(StrEnum):
    URL = "url"
    FILE = "file"
    MARKDOWN = "markdown"
    RST = "rst"


class WikiSource(BaseModel):
    id: str = Field(default_factory=lambda: __import__("uuid").uuid4().hex[:12])
    type: WikiSourceType
    location: str
    title: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now())  # noqa: DTZ005  # naive Timestamps bewusst, konsistent zu DateTime-Spalten ohne TZ
    metadata: dict[str, Any] = Field(default_factory=dict)


class WikiPage(BaseModel):
    id: str = Field(default_factory=lambda: __import__("uuid").uuid4().hex[:12])
    slug: str
    title: str
    content: str = ""
    content_html: str = ""
    status: WikiPageStatus = WikiPageStatus.DRAFT
    tags: list[str] = Field(default_factory=list)
    sources: list[WikiSource] = Field(default_factory=list)
    author: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now())  # noqa: DTZ005  # naive Timestamps bewusst, konsistent zu DateTime-Spalten ohne TZ
    updated_at: datetime = Field(default_factory=lambda: datetime.now())  # noqa: DTZ005  # naive Timestamps bewusst, konsistent zu DateTime-Spalten ohne TZ
    version: int = 1
    metadata: dict[str, Any] = Field(default_factory=dict)


class WikiPageCreate(BaseModel):
    slug: str
    title: str
    content: str = ""
    status: WikiPageStatus = WikiPageStatus.DRAFT
    tags: list[str] = Field(default_factory=list)
    sources: list[WikiSource] = Field(default_factory=list)


class WikiPageUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    status: WikiPageStatus | None = None
    tags: list[str] | None = None
    sources: list[WikiSource] | None = None


class WikiSearchResult(BaseModel):
    page: WikiPage
    score: float = 0.0
    snippet: str = ""