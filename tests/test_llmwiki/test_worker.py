from __future__ import annotations

from homelab.llmwiki.schemas import WikiPage
from homelab.llmwiki.worker import WikiWorker, _fetch_source_task, _process_page_task


class TestWikiWorker:
    def test_enqueue_process_page(self):
        worker = WikiWorker()
        page = WikiPage(slug="test", title="Test", content="# Hello")
        job_id = worker.enqueue_process_page(page)
        assert job_id is not None
        assert len(job_id) == 8

    def test_process_page_task_result(self):
        page = WikiPage(slug="task-test", title="Task Test", content="## Section\n\nSome content")
        result = _process_page_task(page)
        assert result["page_id"] == page.id
        assert result["slug"] == "task-test"
        assert result["content_html_len"] > 0

    def test_fetch_source_task_no_sources(self):
        page = WikiPage(slug="no-sources", title="No Sources")
        result = _fetch_source_task(page)
        assert result["page_id"] == page.id
        assert result["sources"] == {}