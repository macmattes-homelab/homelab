from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from homelab.dataset import Dataset
from homelab.llmwiki.index import WikiIndex
from homelab.llmwiki.models import Page, WikiConfig


class WikiDataset:
    def __init__(self, config: WikiConfig | None = None) -> None:
        self.config = config or WikiConfig()

    # ------------------------------------------------------------------
    # Export: wiki pages -> homelab Dataset
    # ------------------------------------------------------------------

    def export_dataset(
        self,
        pages: list[Page],
        dataset_name: str | None = None,
        branch: str | None = None,
        fmt: str = "delta",
    ) -> Dataset:
        ds_name = dataset_name or self.config.dataset_name
        ds = Dataset(ds_name, branch=branch, fmt=fmt)

        records = [self._page_to_record(p) for p in pages]
        df = pd.DataFrame(records)
        ds.write(df, mode="overwrite")
        return ds

    @staticmethod
    def _page_to_record(page: Page) -> dict[str, Any]:
        return {
            "title": page.title,
            "path": page.path,
            "slug": page.slug,
            "content": page.content,
            "summary": page.summary,
            "source_path": page.source_path or "",
            "updated_at": page.updated_at,
            "metadata": str(page.metadata) if page.metadata else "",
        }

    # ------------------------------------------------------------------
    # Import: homelab Dataset -> wiki pages
    # ------------------------------------------------------------------

    def import_dataset(
        self,
        dataset_name: str | None = None,
        branch: str | None = None,
        fmt: str = "delta",
    ) -> list[Page]:
        ds_name = dataset_name or self.config.dataset_name
        ds = Dataset(ds_name, branch=branch, fmt=fmt)
        df = ds.read()
        df_pd = df.to_pandas() if hasattr(df, "to_pandas") else pd.DataFrame(df)

        pages: list[Page] = []
        for _, row in df_pd.iterrows():
            page = Page(
                title=str(row.get("title", "")),
                path=str(row.get("path", "")),
                content=str(row.get("content", "")),
                metadata={"imported": True},
                source_path=str(row.get("source_path", "")),
                updated_at=str(row.get("updated_at", "")),
            )
            pages.append(page)

        return pages

    # ------------------------------------------------------------------
    # Export index entries to dataset
    # ------------------------------------------------------------------

    def export_index(self, index: WikiIndex, dataset_name: str | None = None) -> Dataset:
        ds_name = dataset_name or f"{self.config.dataset_name}_index"
        ds = Dataset(ds_name, fmt="delta")

        records = []
        for entry in index.list_pages():
            records.append({
                "page_path": entry.page_path,
                "title": entry.title,
                "slug": entry.slug,
                "summary": entry.summary,
                "headings": ", ".join(entry.headings),
                "word_count": entry.word_count,
                "tags": ", ".join(entry.tags),
                "updated_at": entry.updated_at,
            })

        df = pd.DataFrame(records)
        ds.write(df, mode="overwrite")
        return ds

    # ------------------------------------------------------------------
    # Load pages from source directory
    # ------------------------------------------------------------------

    def load_pages_from_source(self, source_dir: str | Path | None = None) -> list[Page]:
        root = Path(source_dir or self.config.source_dir)
        if not root.exists():
            raise FileNotFoundError(f"Source directory not found: {root}")

        index = WikiIndex(self.config)
        entries = index.build(root)
        pages: list[Page] = []
        for entry in entries:
            source_path = root / entry.page_path
            content = source_path.read_text(encoding="utf-8") if source_path.exists() else ""
            pages.append(
                Page(
                    title=entry.title,
                    path=entry.page_path,
                    content=content,
                    source_path=str(source_path),
                    updated_at=entry.updated_at,
                )
            )
        return pages