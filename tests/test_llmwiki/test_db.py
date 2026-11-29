from __future__ import annotations

from homelab.llmwiki.db import Base, WikiPageModel, WikiSourceModel
from homelab.llmwiki.schemas import WikiPage, WikiPageStatus


class TestWikiPageModel:
    def test_to_schema_roundtrip(self):
        page = WikiPage(
            slug="roundtrip",
            title="Round Trip",
            content="# Hello",
            status=WikiPageStatus.PUBLISHED,
            tags=["test", "roundtrip"],
            author="tester",
        )
        model = WikiPageModel.from_schema(page)
        assert model.slug == "roundtrip"
        assert model.title == "Round Trip"
        assert model.status == "published"
        assert model.author == "tester"

        restored = model.to_schema()
        assert restored.slug == page.slug
        assert restored.title == page.title
        assert restored.status == page.status

    def test_model_fields_exist(self):
        model = WikiPageModel(
            id="test-id",
            slug="fields-test",
            title="Fields Test",
        )
        assert hasattr(model, "id")
        assert hasattr(model, "slug")
        assert hasattr(model, "title")
        assert hasattr(model, "content")
        assert hasattr(model, "status")
        assert hasattr(model, "tags_json")
        assert hasattr(model, "metadata_json")
        assert hasattr(model, "version")

    def test_model_string_fields_default_to_none(self):
        model = WikiPageModel(
            id="t2",
            slug="defaults",
            title="Defaults",
        )
        assert model.content is None
        assert model.content_html is None

    def test_cascade_delete(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        engine = create_engine("sqlite://", echo=False)
        Base.metadata.create_all(engine)
        _Session = sessionmaker(bind=engine)
        session = _Session()

        page_model = WikiPageModel(
            id="p1", slug="cascade-test", title="Cascade"
        )
        source_model = WikiSourceModel(
            id="src1", page_id="p1", type="url", location="https://example.com"
        )
        session.add(page_model)
        session.add(source_model)
        session.commit()

        session.delete(page_model)
        session.commit()

        remaining = session.query(WikiSourceModel).all()
        assert len(remaining) == 0
        session.close()
        engine.dispose()