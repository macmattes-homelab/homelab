from __future__ import annotations

from homelab.llmwiki.schemas import WikiSource, WikiSourceType
from homelab.llmwiki.sources import (
    FileSourceConnector,
    MarkdownSourceConnector,
    SourceConnector,
    UrlSourceConnector,
    get_connector,
)


class TestSourceConnectors:
    def test_get_connector_url(self):
        connector = get_connector(WikiSourceType.URL)
        assert isinstance(connector, UrlSourceConnector)

    def test_get_connector_file(self):
        connector = get_connector(WikiSourceType.FILE)
        assert isinstance(connector, FileSourceConnector)

    def test_get_connector_markdown(self):
        connector = get_connector(WikiSourceType.MARKDOWN)
        assert isinstance(connector, MarkdownSourceConnector)

    def test_file_source_connector_not_found(self):
        connector = FileSourceConnector()
        source = WikiSource(type=WikiSourceType.FILE, location="/tmp/nonexistent_file_12345.md")
        import pytest
        with pytest.raises(FileNotFoundError):
            connector.fetch(source)

    def test_file_source_connector_success(self):
        import os
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write("# Test Content")
            f.flush()
            path = f.name
        try:
            connector = FileSourceConnector()
            source = WikiSource(type=WikiSourceType.FILE, location=path)
            content = connector.fetch(source)
            assert "# Test Content" in content
        finally:
            os.unlink(path)

    def test_base_connector_raises(self):
        connector = SourceConnector()
        import pytest
        source = WikiSource(type=WikiSourceType.URL, location="https://example.com")
        with pytest.raises(NotImplementedError):
            connector.fetch(source)