from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from homelab.llmwiki.models import IndexEntry, Page, WikiConfig
from homelab.llmwiki.transform import extract_metadata


class WikiIndex:
    def __init__(self, config: WikiConfig | None = None) -> None:
        self.config = config or WikiConfig()
        self._entries: dict[str, IndexEntry] = {}

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(self, source_dir: str | Path | None = None) -> list[IndexEntry]:
        root = Path(source_dir or self.config.source_dir)
        if not root.exists():
            raise FileNotFoundError(f"Source directory not found: {root}")

        self._entries.clear()
        for file_path in sorted(root.rglob("*")):
            if not file_path.is_file():
                continue
            if file_path.suffix not in self.config.content_extensions:
                continue

            page = self._load_page(file_path, root)
            entry = self._index_page(page)
            self._entries[entry.page_path] = entry

        return list(self._entries.values())

    def _load_page(self, file_path: Path, root: Path) -> Page:
        rel_path = str(file_path.relative_to(root))
        content = file_path.read_text(encoding="utf-8")
        title = self._infer_title(content, rel_path)
        metadata = extract_metadata(content)
        return Page(
            title=title,
            path=rel_path,
            content=content,
            metadata=metadata,
            source_path=str(file_path),
        )

    def _infer_title(self, content: str, fallback: str) -> str:
        for line in content.split("\n"):
            stripped = line.strip()
            if stripped.startswith(("# ", "#!")):
                return stripped.lstrip("#! ").strip()
        return Path(fallback).stem.replace("-", " ").replace("_", " ").title()

    def _index_page(self, page: Page) -> IndexEntry:
        headings = self._extract_headings(page.content)
        word_count = len(page.content.split())
        tags = self._extract_tags(page.content)
        return IndexEntry(
            page_path=page.path,
            title=page.title,
            slug=page.slug,
            summary=page.summary,
            headings=headings,
            word_count=word_count,
            tags=tags,
            updated_at=page.updated_at,
        )

    def _extract_headings(self, content: str) -> list[str]:
        return [
            m.group(2).strip()
            for m in re.finditer(r"^(#{2,6})\s+(.+)$", content, re.MULTILINE)
        ]

    def _extract_tags(self, content: str) -> list[str]:
        tags = set()
        for m in re.finditer(r"(?i)\[!tag:([^\]]+)\]", content):
            for t in m.group(1).split(","):
                tag = t.strip().lower()
                if tag:
                    tags.add(tag)
        return sorted(tags)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self, index_dir: str | Path | None = None) -> Path:
        out_dir = Path(index_dir or self.config.index_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        entries = [self._entry_to_dict(e) for e in self._entries.values()]
        out_path = out_dir / "index.json"
        out_path.write_text(
            json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return out_path

    def load(self, index_dir: str | Path | None = None) -> int:
        in_dir = Path(index_dir or self.config.index_dir)
        in_path = in_dir / "index.json"
        if not in_path.exists():
            return 0

        raw = json.loads(in_path.read_text(encoding="utf-8"))
        self._entries.clear()
        for item in raw:
            entry = IndexEntry(**item)
            self._entries[entry.page_path] = entry
        return len(self._entries)

    @staticmethod
    def _entry_to_dict(e: IndexEntry) -> dict[str, Any]:
        return {
            "page_path": e.page_path,
            "title": e.title,
            "slug": e.slug,
            "summary": e.summary,
            "headings": e.headings,
            "word_count": e.word_count,
            "tags": e.tags,
            "updated_at": e.updated_at,
        }

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def search(self, query: str) -> list[IndexEntry]:
        if not self._entries or not query:
            return []

        q = query.lower().strip()
        scored: list[tuple[IndexEntry, int]] = []

        for entry in self._entries.values():
            score = 0
            if q in entry.title.lower():
                score += 10
            if q in entry.summary.lower():
                score += 5
            for h in entry.headings:
                if q in h.lower():
                    score += 3
            for t in entry.tags:
                if q in t.lower():
                    score += 2
            if q in entry.page_path.lower():
                score += 1

            if score > 0:
                scored.append((entry, score))

        scored.sort(key=lambda x: x[1], reverse=True)
        return [e for e, _ in scored]

    def list_pages(self) -> list[IndexEntry]:
        return sorted(self._entries.values(), key=lambda e: e.page_path)

    def get(self, page_path: str) -> IndexEntry | None:
        return self._entries.get(page_path)

    @property
    def count(self) -> int:
        return len(self._entries)

    @property
    def entries(self) -> dict[str, IndexEntry]:
        return dict(self._entries)