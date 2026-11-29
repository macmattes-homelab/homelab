from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass
class Page:
    title: str
    path: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    source_path: str | None = None
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    @property
    def slug(self) -> str:
        name = Path(self.path).stem
        return name.lower().replace(" ", "-").replace("_", "-")

    @property
    def summary(self) -> str:
        first_line = self.content.strip().split("\n")[0] if self.content else ""
        return first_line.strip("# ").strip()[:200]


@dataclass
class IndexEntry:
    page_path: str
    title: str
    slug: str
    summary: str
    headings: list[str] = field(default_factory=list)
    word_count: int = 0
    tags: list[str] = field(default_factory=list)
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass
class Chunk:
    page_path: str
    title: str
    content: str
    chunk_index: int
    heading: str | None = None
    token_estimate: int = 0


@dataclass
class WikiConfig:
    source_dir: str | Path = "wiki"
    index_dir: str | Path = ".cache/llmwiki/index"
    dataset_name: str = "llmwiki"
    content_extensions: set[str] = field(default_factory=lambda: {".md", ".mdx", ".rst"})
    chunk_size: int = 512
    chunk_overlap: int = 64