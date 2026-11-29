from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, relationship

from homelab.llmwiki.schemas import WikiPage, WikiPageStatus, WikiSource, WikiSourceType


class Base(DeclarativeBase):
    pass


class WikiPageModel(Base):
    __tablename__ = "llmwiki_pages"

    id = Column(String(36), primary_key=True)
    slug = Column(String(512), unique=True, nullable=False, index=True)
    title = Column(String(512), nullable=False)
    content = Column(Text, default="")
    content_html = Column(Text, default="")
    status = Column(String(20), default=WikiPageStatus.DRAFT.value)
    tags_json = Column(Text, default="[]")
    author = Column(String(256), default="")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    version = Column(Integer, default=1)
    metadata_json = Column(Text, default="{}")

    sources = relationship("WikiSourceModel", back_populates="page", cascade="all, delete-orphan")

    def to_schema(self) -> WikiPage:
        return WikiPage(
            id=self.id,
            slug=self.slug,
            title=self.title,
            content=self.content or "",
            content_html=self.content_html or "",
            status=WikiPageStatus(self.status),
            tags=json.loads(self.tags_json or "[]"),
            sources=[s.to_schema() for s in self.sources],
            author=self.author or "",
            created_at=self.created_at or datetime.now(),  # noqa: DTZ005  # naive Timestamps bewusst, konsistent zu DateTime-Spalten ohne TZ
            updated_at=self.updated_at or datetime.now(),  # noqa: DTZ005  # naive Timestamps bewusst, konsistent zu DateTime-Spalten ohne TZ
            version=self.version or 1,
            metadata=json.loads(self.metadata_json or "{}"),
        )

    @staticmethod
    def from_schema(page: WikiPage) -> WikiPageModel:
        return WikiPageModel(
            id=page.id,
            slug=page.slug,
            title=page.title,
            content=page.content,
            content_html=page.content_html,
            status=page.status.value,
            tags_json=json.dumps(page.tags),
            author=page.author,
            created_at=page.created_at,
            updated_at=page.updated_at,
            version=page.version,
            metadata_json=json.dumps(page.metadata),
        )


class WikiSourceModel(Base):
    __tablename__ = "llmwiki_sources"

    id = Column(String(24), primary_key=True)
    page_id = Column(String(36), ForeignKey("llmwiki_pages.id", ondelete="CASCADE"), nullable=False)
    type = Column(String(20), nullable=False)
    location = Column(Text, nullable=False)
    title = Column(String(512), default="")
    created_at = Column(DateTime, default=datetime.now)
    metadata_json = Column(Text, default="{}")

    page = relationship("WikiPageModel", back_populates="sources")

    def to_schema(self) -> WikiSource:
        return WikiSource(
            id=self.id,
            type=WikiSourceType(self.type),
            location=self.location,
            title=self.title or "",
            created_at=self.created_at or datetime.now(),  # noqa: DTZ005  # naive Timestamps bewusst, konsistent zu DateTime-Spalten ohne TZ
            metadata=json.loads(self.metadata_json or "{}"),
        )


def init_db(engine) -> None:
    Base.metadata.create_all(engine)