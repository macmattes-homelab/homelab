from homelab.llmwiki.models import Page
from homelab.llmwiki.transform import (
    chunk_page,
    extract_metadata,
    markdown_to_page,
    page_to_markdown,
)


def test_extract_metadata_with_frontmatter() -> None:
    content = """---
title: My Page
author: tester
---

# Hello
World
"""
    meta = extract_metadata(content)
    assert meta["title"] == "My Page"
    assert meta["author"] == "tester"
    assert meta["_has_frontmatter"] is True


def test_extract_metadata_no_frontmatter() -> None:
    content = "# Just a heading\n\nSome text."
    meta = extract_metadata(content)
    assert meta.get("_has_frontmatter") is not True
    assert meta["heading_h1"] == "Just a heading"


def test_extract_metadata_link_count() -> None:
    content = "# Links\n\n[Google](https://google.com) and [GitHub](https://github.com)"
    meta = extract_metadata(content)
    assert meta["link_count"] == 2


def test_extract_metadata_code_blocks() -> None:
    content = "# Code\n\n```python\nprint('hello')\n```\n\nMore text"
    meta = extract_metadata(content)
    assert meta["code_block_count"] == 1


def test_chunk_page_small_content_single_chunk() -> None:
    page = Page(title="Small", path="small.md", content="# Small\n\nJust a tiny page.")
    chunks = chunk_page(page, chunk_size=100, chunk_overlap=0)
    assert len(chunks) == 1
    assert chunks[0].chunk_index == 0
    assert chunks[0].page_path == "small.md"


def test_chunk_page_splits_by_heading() -> None:
    content = """# Big Page

Introduction paragraph.

## Section One

This is section one with lots of content that should fill up the chunk.

## Section Two

This is section two content.
"""
    page = Page(title="Big", path="big.md", content=content)
    chunks = chunk_page(page, chunk_size=20, chunk_overlap=5)
    assert len(chunks) >= 2


def test_chunk_page_tracks_heading() -> None:
    content = """# Main

Intro.

## Sub

Details.
"""
    page = Page(title="Main", path="main.md", content=content)
    chunks = chunk_page(page, chunk_size=100, chunk_overlap=0)
    assert len(chunks) == 1


def test_chunk_overlap_works() -> None:
    content = "\n\n".join([f"## Section {i}\n{'word ' * 20}" for i in range(5)])
    page = Page(title="Overlap", path="overlap.md", content=content)
    chunks = chunk_page(page, chunk_size=30, chunk_overlap=10)
    assert len(chunks) >= 2


def test_markdown_to_page_extracts_title() -> None:
    page = markdown_to_page("# Hello World\n\nContent here.", path="hello.md")
    assert page.title == "Hello World"
    assert page.path == "hello.md"


def test_markdown_to_page_infers_title_from_path() -> None:
    page = markdown_to_page("Just text.", path="my-page.md")
    assert page.title == "My Page"


def test_page_to_markdown_roundtrip() -> None:
    original = Page(title="Roundtrip", path="trip.md", content="# Roundtrip\n\nPreserve me.")
    markdown = page_to_markdown(original)
    restored = markdown_to_page(markdown, path="trip.md")
    assert restored.title == original.title
    assert original.content.strip() in markdown


def test_page_to_markdown_includes_metadata() -> None:
    page = Page(
        title="Meta",
        path="meta.md",
        content="Body text.",
        metadata={"author": "test", "version": "1"},
    )
    md = page_to_markdown(page)
    assert "author: test" in md
    assert "version: 1" in md
    assert "---" in md


def test_extract_metadata_empty_content() -> None:
    meta = extract_metadata("")
    assert meta.get("code_block_count") == 0
    assert meta.get("link_count") == 0