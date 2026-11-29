import tempfile
from pathlib import Path

from homelab.llmwiki.index import WikiIndex
from homelab.llmwiki.models import WikiConfig


def _write_page(dir_path: Path, rel_path: str, content: str) -> Path:
    path = dir_path / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


SAMPLE_PAGE = """---
title: My Sample
author: test
---

# My Sample Page

This is some content for testing the wiki index.

## Section One

Details about section one.

## Section Two

More details here.

[!tag:python,testing]
"""


def test_build_creates_entries() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(src, "index.md", SAMPLE_PAGE)

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        entries = idx.build(str(src))

        assert len(entries) == 1
        assert entries[0].title == "My Sample Page"
        assert entries[0].slug == "index"


def test_build_multiple_pages() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(src, "page1.md", "# Page One\nContent one")
        _write_page(src, "sub/page2.md", "# Page Two\nContent two")

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        entries = idx.build(str(src))

        assert len(entries) == 2
        paths = [e.page_path for e in entries]
        assert "page1.md" in paths
        assert "sub/page2.md" in paths


def test_build_extracts_headings() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(src, "test.md", "# Title\n\n## H2\n\n### H3\n\nBody")

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        entries = idx.build(str(src))

        assert entries[0].headings == ["H2", "H3"]


def test_build_extracts_tags() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(
            src,
            "test.md",
            "# Title\n[!tag:foo,bar]\n[!tag:baz]\nContent",
        )

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        entries = idx.build(str(src))

        assert entries[0].tags == ["bar", "baz", "foo"]


def test_search_ranks_by_relevance() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(src, "python-intro.md", "# Python Introduction\nPython is great")
        _write_page(src, "java-intro.md", "# Java Introduction\nJava is also great")
        _write_page(src, "advanced-python.md", "# Advanced Python\nDeep Python topics")

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        idx.build(str(src))

        results = idx.search("python")
        assert len(results) == 2
        titles = [r.title for r in results]
        assert "Python Introduction" in titles
        assert "Advanced Python" in titles
        assert "Java Introduction" not in titles


def test_search_empty_query_returns_empty() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(src, "test.md", "# Test\nContent")

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        idx.build(str(src))

        assert idx.search("") == []


def test_search_case_insensitive() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(src, "DataPipeline.md", "# Data Pipeline\nETL processes")

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        idx.build(str(src))

        results = idx.search("DATAPIPELINE")
        assert len(results) == 1


def test_save_and_load(tmp_path: Path) -> None:
    src = tmp_path / "wiki"
    src.mkdir()
    _write_page(src, "hello.md", "# Hello World\nWelcome")

    idx_dir = tmp_path / ".cache" / "llmwiki" / "index"
    idx = WikiIndex(WikiConfig(source_dir=str(src), index_dir=str(idx_dir)))
    idx.build(str(src))
    idx.save(str(idx_dir))

    idx2 = WikiIndex(WikiConfig(index_dir=str(idx_dir)))
    count = idx2.load(str(idx_dir))

    assert count == 1
    entry = idx2.get("hello.md")
    assert entry is not None
    assert entry.title == "Hello World"


def test_save_overwrites(tmp_path: Path) -> None:
    src = tmp_path / "wiki"
    src.mkdir()
    _write_page(src, "a.md", "# A\nContent A")
    _write_page(src, "b.md", "# B\nContent B")

    idx_dir = tmp_path / "index"
    idx = WikiIndex(WikiConfig(index_dir=str(idx_dir)))
    idx.build(str(src))
    idx.save(str(idx_dir))

    assert idx.count == 2

    (src / "b.md").unlink()
    idx.build(str(src))
    idx.save(str(idx_dir))

    idx2 = WikiIndex(WikiConfig())
    idx2.load(str(idx_dir))
    assert idx2.count == 1
    entry = idx2.get("a.md")
    assert entry is not None


def test_list_pages_sorted() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(src, "z.md", "# Z Last")
        _write_page(src, "a.md", "# A First")

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        idx.build(str(src))

        pages = idx.list_pages()
        assert pages[0].page_path == "a.md"
        assert pages[1].page_path == "z.md"


def test_load_missing_index(tmp_path: Path) -> None:
    idx = WikiIndex(WikiConfig())
    count = idx.load(str(tmp_path / "nonexistent"))
    assert count == 0


def test_build_nonexistent_source() -> None:
    idx = WikiIndex(WikiConfig(source_dir="/nonexistent/path"))
    import pytest
    with pytest.raises(FileNotFoundError):
        idx.build("/nonexistent/path")


def test_skips_non_content_extensions() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "wiki"
        src.mkdir()
        _write_page(src, "notes.md", "# Notes\nSome notes")
        _write_page(src, "image.png", "not a wiki page")
        _write_page(src, "data.json", '{"key": "value"}')

        idx = WikiIndex(WikiConfig(source_dir=str(src)))
        entries = idx.build(str(src))

        assert len(entries) == 1
        assert entries[0].page_path == "notes.md"