# Core models (file-based)
# Dataset bridge
from homelab.llmwiki.dataset import WikiDataset
from homelab.llmwiki.index import IndexEntry, WikiIndex
from homelab.llmwiki.models import Chunk, Page, WikiConfig

# DB-backed schemas & registry (web API)
from homelab.llmwiki.schemas import (
    WikiPage,
    WikiPageCreate,
    WikiPageStatus,
    WikiPageUpdate,
    WikiSearchResult,
    WikiSource,
    WikiSourceType,
)
from homelab.llmwiki.transform import (
    chunk_page,
    extract_metadata,
    markdown_to_page,
    page_to_markdown,
)

__all__ = [
    "Chunk",
    "IndexEntry",
    "Page",
    "WikiConfig",
    "WikiDataset",
    "WikiIndex",
    "WikiPage",
    "WikiPageCreate",
    "WikiPageStatus",
    "WikiPageUpdate",
    "WikiSearchResult",
    "WikiSource",
    "WikiSourceType",
    "chunk_page",
    "extract_metadata",
    "markdown_to_page",
    "page_to_markdown",
]