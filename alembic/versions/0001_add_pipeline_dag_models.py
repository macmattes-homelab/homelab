"""Add pipeline_dags, pipeline_nodes, pipeline_edges tables

Revision ID: 0001
Revises:
Create Date: 2026-05-22 20:44:55.569429

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pipeline_dags",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("org", sa.String(255), nullable=False),
        sa.Column("repo", sa.String(255), nullable=False),
        sa.Column("branch", sa.String(255), nullable=False, server_default="main"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org", "repo", "branch", name="uq_pipeline_dag"),
    )
    op.create_table(
        "pipeline_nodes",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("dag_id", sa.String(36), nullable=False),
        sa.Column("step_name", sa.String(255), nullable=False),
        sa.Column("step_type", sa.String(100), nullable=True),
        sa.Column("source_path", sa.Text(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["dag_id"], ["pipeline_dags.id"], ondelete="CASCADE"),
    )
    op.create_table(
        "pipeline_edges",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("dag_id", sa.String(36), nullable=False),
        sa.Column("source_node_id", sa.String(36), nullable=False),
        sa.Column("target_node_id", sa.String(36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["dag_id"], ["pipeline_dags.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_node_id"], ["pipeline_nodes.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["target_node_id"], ["pipeline_nodes.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "dag_id", "source_node_id", "target_node_id", name="uq_pipeline_edge"
        ),
    )


def downgrade() -> None:
    op.drop_table("pipeline_edges")
    op.drop_table("pipeline_nodes")
    op.drop_table("pipeline_dags")
