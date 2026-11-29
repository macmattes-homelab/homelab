from __future__ import annotations

from homelab.llmwiki.schemas import WikiPage, WikiPageStatus, WikiSource, WikiSourceType


class TestWikiPageSchema:
    def test_default_status_is_draft(self):
        page = WikiPage(slug="test-page", title="Test Page")
        assert page.status == WikiPageStatus.DRAFT
        assert page.id is not None

    def test_custom_status(self):
        page = WikiPage(slug="published", title="Published", status=WikiPageStatus.PUBLISHED)
        assert page.status == WikiPageStatus.PUBLISHED

    def test_with_sources(self):
        source = WikiSource(type=WikiSourceType.URL, location="https://example.com", title="Example")
        page = WikiPage(slug="sourced", title="Sourced Page", sources=[source])
        assert len(page.sources) == 1
        assert page.sources[0].type == WikiSourceType.URL

    def test_page_with_tags(self):
        page = WikiPage(slug="tagged", title="Tagged", tags=["llm", "wiki"])
        assert page.tags == ["llm", "wiki"]

    def test_version_increments(self):
        page = WikiPage(slug="v1", title="Version 1")
        assert page.version == 1


class TestWikiSource:
    def test_url_source(self):
        src = WikiSource(type=WikiSourceType.URL, location="https://example.com")
        assert src.type == WikiSourceType.URL

    def test_file_source(self):
        src = WikiSource(type=WikiSourceType.FILE, location="/tmp/test.md")
        assert src.type == WikiSourceType.FILE

    def test_source_auto_id(self):
        src = WikiSource(type=WikiSourceType.MARKDOWN, location="https://example.com/test.md")
        assert len(src.id) == 12