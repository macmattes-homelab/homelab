from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime

from homelab.llmwiki.schemas import WikiPage

_log = logging.getLogger("homelab.llmwiki.pipeline")


class WikiPipeline:
    def process(self, page: WikiPage) -> WikiPage:
        _log.info("Processing page: %s (%s)", page.slug, page.id)
        page.content_html = self._render_html(page.content)
        page = self._update_metadata(page)
        return page

    def _render_html(self, markdown_text: str) -> str:
        try:
            import markdown  # optionale Dependency, Fallback weiter unten
            return markdown.markdown(
                markdown_text,
                extensions=[
                    "markdown.extensions.fenced_code",
                    "markdown.extensions.codehilite",
                    "markdown.extensions.tables",
                    "markdown.extensions.toc",
                ],
            )
        except ImportError:
            return f"<pre>{markdown_text}</pre>"

    def _extract_tags(self, content: str) -> list[str]:
        tags = set()
        pattern = r"\[\[([^\]]+)\]\]"
        for match in re.finditer(pattern, content):
            tag = match.group(1).strip().lower()
            if tag:
                tags.add(tag)
        return sorted(tags)

    def _compute_content_hash(self, content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]

    def _update_metadata(self, page: WikiPage) -> WikiPage:
        word_count = len(page.content.split())
        char_count = len(page.content)
        content_hash = self._compute_content_hash(page.content)
        tags = self._extract_tags(page.content)
        if tags:
            page.tags = list(set(page.tags + tags))
        page.metadata.update({
            "word_count": word_count,
            "char_count": char_count,
            "content_hash": content_hash,
            "processed_at": datetime.now().isoformat(),  # noqa: DTZ005  # naive Timestamps bewusst, konsistent zu DateTime-Spalten ohne TZ
        })
        return page


def process_page(page: WikiPage) -> WikiPage:
    pipeline = WikiPipeline()
    return pipeline.process(page)