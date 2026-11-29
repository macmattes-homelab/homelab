from __future__ import annotations

from homelab.llmwiki.pipeline import WikiPipeline, process_page
from homelab.llmwiki.schemas import WikiPage


class TestWikiPipeline:
    def test_render_html_converts_markdown(self):
        pipeline = WikiPipeline()
        html = pipeline._render_html("# Hello\n\nThis is **bold**")
        assert "<h1>" in html or "<h1" in html
        assert "Hello" in html
        assert "<strong>" in html or "<b>" in html or "bold" in html

    def test_extract_tags_from_content(self):
        pipeline = WikiPipeline()
        tags = pipeline._extract_tags("Some text [[llm]] and [[wiki]] and [[llm]] again")
        assert "llm" in tags
        assert "wiki" in tags
        assert len(tags) == 2

    def test_extract_tags_empty(self):
        pipeline = WikiPipeline()
        tags = pipeline._extract_tags("No wiki links here")
        assert tags == []

    def test_compute_content_hash(self):
        pipeline = WikiPipeline()
        h1 = pipeline._compute_content_hash("hello world")
        h2 = pipeline._compute_content_hash("hello world")
        h3 = pipeline._compute_content_hash("different content")
        assert h1 == h2
        assert h1 != h3
        assert len(h1) == 16

    def test_process_page_adds_metadata(self):
        page = WikiPage(slug="test", title="Test", content="# Hello World")
        result = process_page(page)
        assert "word_count" in result.metadata
        assert "char_count" in result.metadata
        assert "content_hash" in result.metadata
        assert "processed_at" in result.metadata
        assert result.metadata["word_count"] == 3

    def test_process_page_renders_html(self):
        page = WikiPage(slug="html", title="HTML Test", content="# Title\n\nParagraph")
        result = process_page(page)
        assert result.content_html is not None
        assert len(result.content_html) > 0

    def test_tags_from_wikilinks(self):
        page = WikiPage(slug="wikilinks", title="Wiki Links", content="See [[machine-learning]] and [[nlp]]")
        result = process_page(page)
        assert "machine-learning" in result.tags
        assert "nlp" in result.tags