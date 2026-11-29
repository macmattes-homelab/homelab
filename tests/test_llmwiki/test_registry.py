from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from homelab.llmwiki.db import Base
from homelab.llmwiki.registry import WikiRegistry
from homelab.llmwiki.schemas import WikiPage, WikiPageStatus


@pytest.fixture
def session():
    engine = create_engine("sqlite://", echo=False)
    Base.metadata.create_all(engine)
    _Session = sessionmaker(bind=engine)
    s = _Session()
    yield s
    s.close()
    engine.dispose()


class TestWikiRegistry:
    def test_create_and_get_page(self, session: Session):
        reg = WikiRegistry(session)
        page = WikiPage(slug="hello", title="Hello World", content="# Hello", author="testuser")
        created = reg.create_page(page)
        assert created.id is not None

        fetched = reg.get_page(created.id)
        assert fetched is not None
        assert fetched.slug == "hello"
        assert fetched.title == "Hello World"

    def test_create_duplicate_slug(self, session: Session):
        reg = WikiRegistry(session)
        page = WikiPage(slug="dup", title="First")
        reg.create_page(page)
        with pytest.raises(ValueError, match="already exists"):
            reg.create_page(WikiPage(slug="dup", title="Second"))

    def test_get_by_slug(self, session: Session):
        reg = WikiRegistry(session)
        reg.create_page(WikiPage(slug="my-page", title="My Page"))
        page = reg.get_by_slug("my-page")
        assert page is not None
        assert page.title == "My Page"

    def test_update_page(self, session: Session):
        reg = WikiRegistry(session)
        created = reg.create_page(WikiPage(slug="update", title="Original"))
        updated = reg.update_page(created.id, {"title": "Updated", "content": "New content"})
        assert updated is not None
        assert updated.title == "Updated"
        assert updated.content == "New content"
        assert updated.version == 2

    def test_update_nonexistent(self, session: Session):
        reg = WikiRegistry(session)
        result = reg.update_page("nonexistent", {"title": "Nope"})
        assert result is None

    def test_delete_page(self, session: Session):
        reg = WikiRegistry(session)
        created = reg.create_page(WikiPage(slug="delete-me", title="Delete Me"))
        assert reg.delete_page(created.id) is True
        assert reg.get_page(created.id) is None

    def test_delete_nonexistent(self, session: Session):
        reg = WikiRegistry(session)
        assert reg.delete_page("nonexistent") is False

    def test_list_pages(self, session: Session):
        reg = WikiRegistry(session)
        reg.create_page(WikiPage(slug="a", title="A"))
        reg.create_page(WikiPage(slug="b", title="B"))
        reg.create_page(WikiPage(slug="c", title="C", status=WikiPageStatus.PUBLISHED))

        all_pages = reg.list_pages()
        assert len(all_pages) == 3

        published = reg.list_pages(status=WikiPageStatus.PUBLISHED)
        assert len(published) == 1

        drafts = reg.list_pages(status=WikiPageStatus.DRAFT)
        assert len(drafts) == 2

    def test_search_pages(self, session: Session):
        reg = WikiRegistry(session)
        reg.create_page(WikiPage(slug="python", title="Python Guide", content="Learn Python programming"))
        reg.create_page(WikiPage(slug="java", title="Java Guide", content="Learn Java"))

        results = reg.search_pages("Python")
        assert len(results) >= 1
        assert any(r.page.slug == "python" for r in results)

    def test_search_no_results(self, session: Session):
        reg = WikiRegistry(session)
        results = reg.search_pages("nonexistent")
        assert results == []

    def test_count_pages(self, session: Session):
        reg = WikiRegistry(session)
        assert reg.count_pages() == 0
        reg.create_page(WikiPage(slug="p1", title="P1"))
        reg.create_page(WikiPage(slug="p2", title="P2", status=WikiPageStatus.PUBLISHED))
        assert reg.count_pages() == 2
        assert reg.count_pages(status=WikiPageStatus.DRAFT) == 1
        assert reg.count_pages(status=WikiPageStatus.PUBLISHED) == 1