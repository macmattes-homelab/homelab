from homelab.llmwiki.models import Chunk, IndexEntry, Page, WikiConfig


def test_page_defaults() -> None:
    p = Page(title="Test", path="docs/test.md", content="# Hello\nWorld")
    assert p.title == "Test"
    assert p.path == "docs/test.md"
    assert p.slug == "test"
    assert p.summary == "Hello"


def test_page_slug_from_path() -> None:
    p = Page(title="My Page", path="my-page.md", content="content")
    assert p.slug == "my-page"


def test_page_summary_strips_heading_markers() -> None:
    p = Page(title="X", path="x.md", content="## Overview\n\nSome text here")
    assert p.summary == "Overview"


def test_page_summary_empty_content() -> None:
    p = Page(title="X", path="x.md", content="")
    assert p.summary == ""


def test_index_entry_defaults() -> None:
    e = IndexEntry(page_path="test.md", title="Test", slug="test", summary="A test page")
    assert e.word_count == 0
    assert e.headings == []
    assert e.tags == []
    assert e.updated_at is not None


def test_chunk_dataclass() -> None:
    c = Chunk(page_path="p.md", title="P", content="hello", chunk_index=0)
    assert c.chunk_index == 0
    assert c.heading is None
    assert c.token_estimate == 0


def test_wiki_config_defaults() -> None:
    cfg = WikiConfig()
    assert cfg.source_dir == "wiki"
    assert cfg.chunk_size == 512
    assert chunk_overlap(cfg) == 64
    assert ".md" in cfg.content_extensions


def chunk_overlap(cfg: WikiConfig) -> int:
    return cfg.chunk_overlap