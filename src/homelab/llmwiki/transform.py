from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from homelab.llmwiki.models import Chunk, Page, WikiConfig


def extract_metadata(content: str) -> dict[str, Any]:
    meta: dict[str, Any] = {}

    frontmatter_match = re.match(
        r"^---\s*\n(.*?)\n---\s*\n", content, re.DOTALL
    )
    if frontmatter_match:
        block = frontmatter_match.group(1)
        for line in block.split("\n"):
            line = line.strip()
            if ":" in line:
                key, _, value = line.partition(":")
                meta[key.strip()] = value.strip().strip('"').strip("'")
        meta["_has_frontmatter"] = True

    heading1 = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
    if heading1:
        meta["heading_h1"] = heading1.group(1).strip()

    link_count = len(re.findall(r"\[([^\]]+)\]\(([^)]+)\)", content))
    meta["link_count"] = link_count

    code_block_count = len(re.findall(r"```", content)) // 2
    meta["code_block_count"] = code_block_count

    return meta


def chunk_page(
    page: Page,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> list[Chunk]:
    size = chunk_size or WikiConfig.chunk_size
    overlap = chunk_overlap or WikiConfig.chunk_overlap

    chunks: list[Chunk] = []
    sections = _split_by_headings(page.content)

    current_parts: list[str] = []
    current_heading: str | None = None
    current_len = 0

    for heading, body in sections:
        section_text = (heading + "\n" + body) if heading else body
        section_words = len(section_text.split())

        if current_len + section_words > size and current_parts:
            combined = "\n\n".join(current_parts)
            chunks.append(
                Chunk(
                    page_path=page.path,
                    title=page.title,
                    content=combined,
                    chunk_index=len(chunks),
                    heading=current_heading,
                    token_estimate=current_len,
                )
            )
            overlap_text = _take_tail(current_parts, overlap)
            current_parts = list(overlap_text)
            current_len = sum(len(p.split()) for p in current_parts)

        current_parts.append(section_text)
        current_len += section_words
        if heading:
            current_heading = heading

    if current_parts:
        combined = "\n\n".join(current_parts)
        chunks.append(
            Chunk(
                page_path=page.path,
                title=page.title,
                content=combined,
                chunk_index=len(chunks),
                heading=current_heading,
                token_estimate=current_len,
            )
        )

    return chunks


def _split_by_headings(content: str) -> list[tuple[str | None, str]]:
    sections: list[tuple[str | None, str]] = []
    lines = content.split("\n")
    current_heading: str | None = None
    current_body: list[str] = []

    for line in lines:
        if re.match(r"^#{2,6}\s+", line):
            if current_body or current_heading:
                sections.append((current_heading, "\n".join(current_body).strip()))
            current_heading = line.strip()
            current_body = []
        else:
            current_body.append(line)

    if current_body or current_heading:
        sections.append((current_heading, "\n".join(current_body).strip()))

    return sections


def _take_tail(parts: list[str], overlap_words: int) -> list[str]:
    result: list[str] = []
    count = 0
    for part in reversed(parts):
        words = part.split()
        if count + len(words) > overlap_words:
            remaining = overlap_words - count
            if remaining > 0:
                result.insert(0, " ".join(words[-remaining:]))
            break
        result.insert(0, part)
        count += len(words)
    return result


def markdown_to_page(content: str, path: str = "") -> Page:
    title = ""
    for line in content.split("\n"):
        stripped = line.strip()
        if stripped.startswith(("# ", "#!")):
            title = stripped.lstrip("#! ").strip()
            break

    if not title:
        title = Path(path).stem.replace("-", " ").replace("_", " ").title()

    return Page(title=title, path=path, content=content)


def page_to_markdown(page: Page) -> str:
    lines: list[str] = []

    if page.metadata:
        lines.append("---")
        for key, value in page.metadata.items():
            if key.startswith("_"):
                continue
            lines.append(f"{key}: {value}")
        lines.append("---")
        lines.append("")

    if not page.content.startswith("#"):
        lines.append(f"# {page.title}")
        lines.append("")

    lines.append(page.content)

    return "\n".join(lines)