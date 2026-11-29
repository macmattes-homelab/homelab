from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from homelab.llmwiki.db import WikiPageModel
from homelab.llmwiki.schemas import WikiPage, WikiPageStatus, WikiSearchResult

_log = logging.getLogger("homelab.llmwiki.registry")


class WikiRegistry:
    def __init__(self, session: Session):
        self.session = session

    def create_page(self, page: WikiPage) -> WikiPage:
        existing = self.get_by_slug(page.slug)
        if existing:
            raise ValueError(f"Page with slug '{page.slug}' already exists")
        model = WikiPageModel.from_schema(page)
        self.session.add(model)
        self.session.commit()
        self.session.refresh(model)
        _log.info("Created page: %s (%s)", page.slug, page.id)
        return model.to_schema()

    def get_page(self, page_id: str) -> WikiPage | None:
        model = self.session.query(WikiPageModel).filter(WikiPageModel.id == page_id).first()
        return model.to_schema() if model else None

    def get_by_slug(self, slug: str) -> WikiPage | None:
        model = self.session.query(WikiPageModel).filter(WikiPageModel.slug == slug).first()
        return model.to_schema() if model else None

    def update_page(self, page_id: str, updates: dict[str, Any]) -> WikiPage | None:
        model = self.session.query(WikiPageModel).filter(WikiPageModel.id == page_id).first()
        if not model:
            return None

        if "title" in updates:
            model.title = updates["title"]
        if "content" in updates:
            model.content = updates["content"]
        if "status" in updates:
            model.status = updates["status"].value if isinstance(updates["status"], WikiPageStatus) else updates["status"]
        if "tags" in updates:
            model.tags_json = json.dumps(updates["tags"])
        if "author" in updates:
            model.author = updates["author"]

        model.version += 1
        model.updated_at = datetime.now()  # noqa: DTZ005  # naive Timestamps bewusst, konsistent zu DateTime-Spalten ohne TZ
        self.session.commit()
        self.session.refresh(model)
        _log.info("Updated page: %s (%s)", model.slug, page_id)
        return model.to_schema()

    def delete_page(self, page_id: str) -> bool:
        model = self.session.query(WikiPageModel).filter(WikiPageModel.id == page_id).first()
        if not model:
            return False
        self.session.delete(model)
        self.session.commit()
        _log.info("Deleted page: %s", page_id)
        return True

    def list_pages(
        self,
        status: WikiPageStatus | None = None,
        tag: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[WikiPage]:
        query = self.session.query(WikiPageModel)
        if status:
            query = query.filter(WikiPageModel.status == status.value)
        if tag:
            query = query.filter(WikiPageModel.tags_json.like(f"%{tag}%"))
        query = query.order_by(WikiPageModel.updated_at.desc()).limit(limit).offset(offset)
        return [m.to_schema() for m in query.all()]

    def search_pages(self, query_text: str, limit: int = 20) -> list[WikiSearchResult]:
        query = self.session.query(WikiPageModel).filter(
            or_(
                WikiPageModel.title.ilike(f"%{query_text}%"),
                WikiPageModel.content.ilike(f"%{query_text}%"),
                WikiPageModel.tags_json.ilike(f"%{query_text}%"),
            )
        ).limit(limit).all()

        results: list[WikiSearchResult] = []
        for model in query:
            page = model.to_schema()
            snippet = page.content[:200] if page.content else ""
            results.append(WikiSearchResult(page=page, score=1.0, snippet=snippet))
        return results

    def count_pages(self, status: WikiPageStatus | None = None) -> int:
        query = self.session.query(WikiPageModel)
        if status:
            query = query.filter(WikiPageModel.status == status.value)
        return query.count()