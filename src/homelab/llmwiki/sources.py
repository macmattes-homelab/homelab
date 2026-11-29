from __future__ import annotations

import logging
import re
from pathlib import Path

import requests

from homelab.llmwiki.schemas import WikiSource, WikiSourceType

_log = logging.getLogger("homelab.llmwiki.sources")


class SourceConnector:
    def fetch(self, source: WikiSource) -> str:
        raise NotImplementedError


class UrlSourceConnector(SourceConnector):
    def fetch(self, source: WikiSource) -> str:
        resp = requests.get(source.location, timeout=30)
        resp.raise_for_status()
        html = resp.text
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text).strip()
        return text


class FileSourceConnector(SourceConnector):
    def fetch(self, source: WikiSource) -> str:
        path = Path(source.location)
        if not path.exists():
            raise FileNotFoundError(f"Source file not found: {source.location}")
        return path.read_text(encoding="utf-8")


class MarkdownSourceConnector(SourceConnector):
    def fetch(self, source: WikiSource) -> str:
        resp = requests.get(source.location, timeout=30)
        resp.raise_for_status()
        return resp.text


def get_connector(source_type: WikiSourceType) -> SourceConnector:
    if source_type == WikiSourceType.URL:
        return UrlSourceConnector()
    elif source_type == WikiSourceType.FILE:
        return FileSourceConnector()
    elif source_type == WikiSourceType.MARKDOWN:
        return MarkdownSourceConnector()
    raise ValueError(f"Unsupported source type: {source_type}")


def fetch_source(source: WikiSource) -> str:
    connector = get_connector(source.type)
    content = connector.fetch(source)
    _log.info("Fetched source %s (%s): %d chars", source.id, source.type.value, len(content))
    return content