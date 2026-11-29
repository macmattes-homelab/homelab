from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import ClassVar

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class ExecutionRunStatus:
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    RELEASED = "released"

    CHOICES: ClassVar[set[str]] = {PENDING, RUNNING, COMPLETED, FAILED, RELEASED}


class ExecutionRun(Base):
    __tablename__ = "execution_runs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    pipeline_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("pipeline_dags.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ExecutionRunStatus.PENDING, index=True
    )
    trigger: Mapped[str | None] = mapped_column(String(50), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(
        "metadata", Text, nullable=True, default=None
    )


class PipelineDag(Base):
    __tablename__ = "pipeline_dags"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    org: Mapped[str] = mapped_column(String(255), nullable=False)
    repo: Mapped[str] = mapped_column(String(255), nullable=False)
    branch: Mapped[str] = mapped_column(String(255), nullable=False, default="main")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    nodes = relationship(
        "PipelineNode", back_populates="dag", cascade="all, delete-orphan"
    )
    edges = relationship(
        "PipelineEdge", back_populates="dag", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("org", "repo", "branch", name="uq_pipeline_dag"),
    )


class PipelineNode(Base):
    __tablename__ = "pipeline_nodes"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    dag_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_dags.id"), nullable=False
    )
    step_name: Mapped[str] = mapped_column(String(255), nullable=False)
    step_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    node_metadata: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True, default=None)

    dag = relationship("PipelineDag", back_populates="nodes")
    outgoing_edges = relationship(
        "PipelineEdge",
        back_populates="source_node",
        foreign_keys="PipelineEdge.source_node_id",
        cascade="all, delete-orphan",
    )
    incoming_edges = relationship(
        "PipelineEdge",
        back_populates="target_node",
        foreign_keys="PipelineEdge.target_node_id",
        cascade="all, delete-orphan",
    )


class PipelineEdge(Base):
    __tablename__ = "pipeline_edges"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    dag_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_dags.id"), nullable=False
    )
    source_node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_nodes.id"), nullable=False
    )
    target_node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipeline_nodes.id"), nullable=False
    )

    dag = relationship("PipelineDag", back_populates="edges")
    source_node = relationship(
        "PipelineNode",
        back_populates="outgoing_edges",
        foreign_keys=[source_node_id],
    )
    target_node = relationship(
        "PipelineNode",
        back_populates="incoming_edges",
        foreign_keys=[target_node_id],
    )

    __table_args__ = (
        UniqueConstraint(
            "dag_id", "source_node_id", "target_node_id", name="uq_pipeline_edge"
        ),
    )
