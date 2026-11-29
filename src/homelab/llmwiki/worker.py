from __future__ import annotations

import logging

from homelab.llmwiki.pipeline import process_page
from homelab.llmwiki.schemas import WikiPage
from homelab.llmwiki.sources import fetch_source
from homelab.worker.async_worker import AsyncWorker, get_worker

_log = logging.getLogger("homelab.llmwiki.worker")


class WikiWorker:
    def __init__(self, worker: AsyncWorker | None = None):
        self._worker = worker or get_worker()

    def enqueue_process_page(self, page: WikiPage) -> str:
        return self._worker.enqueue(_process_page_task, page)

    def enqueue_fetch_source(self, page: WikiPage) -> str:
        return self._worker.enqueue(_fetch_source_task, page)


def _process_page_task(page: WikiPage) -> dict:
    _log.info("Worker processing page: %s", page.slug)
    result = process_page(page)
    return {
        "page_id": result.id,
        "slug": result.slug,
        "content_html_len": len(result.content_html),
        "status": result.status.value,
    }


def _fetch_source_task(page: WikiPage) -> dict:
    _log.info("Worker fetching sources for page: %s", page.slug)
    contents = {}
    for source in page.sources:
        try:
            content = fetch_source(source)
            contents[source.id] = {"status": "ok", "length": len(content)}
        except Exception as e:  # noqa: BLE001  # Fehler einer Source wird pro Source protokolliert
            contents[source.id] = {"status": "error", "error": str(e)}
    return {"page_id": page.id, "slug": page.slug, "sources": contents}