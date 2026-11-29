from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from .db import (
    ExecutionRun,
    ExecutionRunStatus,
    PipelineDag,
    PipelineEdge,
    PipelineNode,
)
from .graph import (
    Dag,
    DagBuilder,
    VisualDag,
    VisualDagBuilder,
    build_dag,
    build_visual_dag,
)
from .step import Step


class PipelineService:
    def __init__(self, session: Session | AsyncSession) -> None:
        self._session = session
        self._is_async = isinstance(session, AsyncSession)

    def build_and_store(
        self, org: str, repo: str, branch: str, steps: list[Step]
    ) -> PipelineDag:
        dag = build_dag(steps)
        dag.topological_sort()
        return self._store_dag_from_steps(dag, org, repo, branch)

    def build_and_store_from_dirs(
        self, org: str, repo: str, branch: str, pipelines_dirs: list[str]
    ) -> PipelineDag:
        builder = DagBuilder()
        for path in pipelines_dirs:
            builder.add_path(path)
        dag = builder.build()
        return self.store_dag(dag, org, repo, branch)

    def store_dag(self, dag: Dag, org: str, repo: str, branch: str) -> PipelineDag:
        return self._store_dag_from_steps(dag, org, repo, branch)

    def _store_dag_from_steps(
        self, dag: Dag, org: str, repo: str, branch: str
    ) -> PipelineDag:
        pipeline = PipelineDag(org=org, repo=repo, branch=branch)
        self._session.add(pipeline)
        self._session.flush()

        node_map: dict[str, PipelineNode] = {}
        for name, step in dag.steps.items():
            node = PipelineNode(
                dag_id=pipeline.id,
                step_name=name,
                step_type="transform",
                source_path=str(step.source_path),
                node_metadata={
                    "inputs": step.inputs,
                    "outputs": step.outputs,
                },
            )
            self._session.add(node)
            node_map[name] = node
        self._session.flush()

        for src_name, dst_names in dag.edges.items():
            for dst_name in dst_names:
                edge = PipelineEdge(
                    dag_id=pipeline.id,
                    source_node_id=node_map[src_name].id,
                    target_node_id=node_map[dst_name].id,
                )
                self._session.add(edge)

        self._session.commit()
        return pipeline

    # ── Visual DAG (with Dataset nodes) ─────────────────────────────────

    def build_and_store_visual(
        self, org: str, repo: str, branch: str, steps: list[Step]
    ) -> PipelineDag:
        """Build and store a visual DAG with Dataset nodes for frontend visualization."""
        dag = build_visual_dag(steps)
        return self._store_visual_dag(dag, org, repo, branch)

    def build_and_store_visual_from_dirs(
        self, org: str, repo: str, branch: str, pipelines_dirs: list[str]
    ) -> PipelineDag:
        """Build and store visual DAG from pipeline directories."""
        builder = VisualDagBuilder()
        for path in pipelines_dirs:
            builder.add_path(path)
        dag = builder.build()
        return self._store_visual_dag(dag, org, repo, branch)

    def _store_visual_dag(
        self, dag: VisualDag, org: str, repo: str, branch: str
    ) -> PipelineDag:
        """Store a VisualDag with Dataset and Step nodes (sync version)."""
        pipeline = PipelineDag(org=org, repo=repo, branch=branch)
        self._session.add(pipeline)
        self._session.flush()

        node_map: dict[str, PipelineNode] = {}
        for node_id, node in dag.nodes.items():
            if node.type == "dataset":
                # Dataset node
                pipeline_node = PipelineNode(
                    dag_id=pipeline.id,
                    step_name=node.name,  # Use dataset name as step_name for datasets
                    step_type="dataset",
                    source_path=None,
                    node_metadata={
                        "dataset_name": node.name,
                    },
                )
            else:
                # Step node
                pipeline_node = PipelineNode(
                    dag_id=pipeline.id,
                    step_name=node.name,
                    step_type="transform",
                    source_path=node.source_path,
                    node_metadata={
                        "inputs": node.inputs or [],
                        "outputs": node.outputs or [],
                    },
                )
            self._session.add(pipeline_node)
            node_map[node_id] = pipeline_node
        self._session.flush()

        for edge in dag.edges:
            edge_record = PipelineEdge(
                dag_id=pipeline.id,
                source_node_id=node_map[edge.from_node].id,
                target_node_id=node_map[edge.to_node].id,
            )
            self._session.add(edge_record)

        self._session.commit()
        return pipeline

    async def _store_visual_dag_async(
        self, dag: VisualDag, org: str, repo: str, branch: str
    ) -> PipelineDag:
        """Store a VisualDag with Dataset and Step nodes (async version)."""
        s = cast(AsyncSession, self._session)
        pipeline = PipelineDag(org=org, repo=repo, branch=branch)
        s.add(pipeline)
        await s.flush()

        node_map: dict[str, PipelineNode] = {}
        for node_id, node in dag.nodes.items():
            if node.type == "dataset":
                # Dataset node
                pipeline_node = PipelineNode(
                    dag_id=pipeline.id,
                    step_name=node.name,  # Use dataset name as step_name for datasets
                    step_type="dataset",
                    source_path=None,
                    node_metadata={
                        "dataset_name": node.name,
                    },
                )
            else:
                # Step node
                pipeline_node = PipelineNode(
                    dag_id=pipeline.id,
                    step_name=node.name,
                    step_type="transform",
                    source_path=node.source_path,
                    node_metadata={
                        "inputs": node.inputs or [],
                        "outputs": node.outputs or [],
                    },
                )
            s.add(pipeline_node)
            node_map[node_id] = pipeline_node
        await s.flush()

        for edge in dag.edges:
            edge_record = PipelineEdge(
                dag_id=pipeline.id,
                source_node_id=node_map[edge.from_node].id,
                target_node_id=node_map[edge.to_node].id,
            )
            s.add(edge_record)

        await s.commit()
        return pipeline

    def get_pipeline(
        self, org: str, repo: str, branch: str = "main"
    ) -> dict[str, Any] | None:
        stmt = (
            select(PipelineDag)
            .where(PipelineDag.org == org)
            .where(PipelineDag.repo == repo)
            .where(PipelineDag.branch == branch)
        )
        pipeline = self._session.execute(stmt).scalar_one_or_none()
        if pipeline is None:
            return None

        return self._dag_to_dict(pipeline)

    def list_pipelines(self) -> list[dict[str, Any]]:
        stmt = select(PipelineDag).order_by(PipelineDag.updated_at.desc())
        pipelines = self._session.execute(stmt).scalars().all()
        return [self._dag_to_dict(p) for p in pipelines]

    def list_pipelines_by_project(
        self, org: str, repo: str
    ) -> list[dict[str, Any]]:
        stmt = (
            select(PipelineDag)
            .where(PipelineDag.org == org)
            .where(PipelineDag.repo == repo)
            .order_by(PipelineDag.updated_at.desc())
        )
        pipelines = self._session.execute(stmt).scalars().all()
        return [self._dag_to_dict(p) for p in pipelines]

    def delete_pipeline(
        self, org: str, repo: str, branch: str = "main"
    ) -> bool:
        stmt = (
            select(PipelineDag)
            .where(PipelineDag.org == org)
            .where(PipelineDag.repo == repo)
            .where(PipelineDag.branch == branch)
        )
        pipeline = self._session.execute(stmt).scalar_one_or_none()
        if pipeline is None:
            return False
        self._session.delete(pipeline)
        self._session.commit()
        return True

    async def store_dag_async(self, dag: Dag, org: str, repo: str, branch: str) -> PipelineDag:
        s = cast(AsyncSession, self._session)
        pipeline = PipelineDag(org=org, repo=repo, branch=branch)
        s.add(pipeline)
        await s.flush()

        node_map: dict[str, PipelineNode] = {}
        for name, step in dag.steps.items():
            node = PipelineNode(
                dag_id=pipeline.id,
                step_name=name,
                step_type="transform",
                source_path=str(step.source_path),
                node_metadata={
                    "inputs": step.inputs,
                    "outputs": step.outputs,
                },
            )
            s.add(node)
            node_map[name] = node
        await s.flush()

        for src_name, dst_names in dag.edges.items():
            for dst_name in dst_names:
                edge = PipelineEdge(
                    dag_id=pipeline.id,
                    source_node_id=node_map[src_name].id,
                    target_node_id=node_map[dst_name].id,
                )
                s.add(edge)

        await s.commit()
        return pipeline

    async def get_pipeline_async(
        self, org: str, repo: str, branch: str = "main"
    ) -> dict[str, Any] | None:
        s = cast(AsyncSession, self._session)
        stmt = (
            select(PipelineDag)
            .where(PipelineDag.org == org)
            .where(PipelineDag.repo == repo)
            .where(PipelineDag.branch == branch)
        )
        result = await s.execute(stmt)
        pipeline = result.scalar_one_or_none()
        if pipeline is None:
            return None
        return self._dag_to_dict(pipeline)

    async def list_pipelines_async(self) -> list[dict[str, Any]]:
        s = cast(AsyncSession, self._session)
        stmt = select(PipelineDag).order_by(PipelineDag.updated_at.desc())
        result = await s.execute(stmt)
        pipelines = result.scalars().all()
        return [self._dag_to_dict(p) for p in pipelines]

    async def list_pipelines_by_project_async(
        self, org: str, repo: str
    ) -> list[dict[str, Any]]:
        s = cast(AsyncSession, self._session)
        stmt = (
            select(PipelineDag)
            .where(PipelineDag.org == org)
            .where(PipelineDag.repo == repo)
            .order_by(PipelineDag.updated_at.desc())
        )
        result = await s.execute(stmt)
        pipelines = result.scalars().all()
        return [self._dag_to_dict(p) for p in pipelines]

    async def delete_pipeline_async(
        self, org: str, repo: str, branch: str = "main"
    ) -> bool:
        s = cast(AsyncSession, self._session)
        stmt = (
            select(PipelineDag)
            .where(PipelineDag.org == org)
            .where(PipelineDag.repo == repo)
            .where(PipelineDag.branch == branch)
        )
        result = await s.execute(stmt)
        pipeline = result.scalar_one_or_none()
        if pipeline is None:
            return False
        s.delete(pipeline)
        await s.commit()
        return True

    @staticmethod
    def _dag_to_dict(pipeline: PipelineDag) -> dict[str, Any]:
        return {
            "id": pipeline.id,
            "org": pipeline.org,
            "repo": pipeline.repo,
            "branch": pipeline.branch,
            "created_at": str(pipeline.created_at),
            "updated_at": str(pipeline.updated_at),
            "nodes": [
                {
                    "id": n.id,
                    "step_name": n.step_name,
                    "step_type": n.step_type,
                    "source_path": n.source_path,
                    "metadata": n.node_metadata,
                }
                for n in pipeline.nodes
            ],
            "edges": [
                {
                    "id": e.id,
                    "source_node_id": e.source_node_id,
                    "target_node_id": e.target_node_id,
                }
                for e in pipeline.edges
            ],
        }

    # ── Execution Runs ─────────────────────────────────────────────────

    def create_run(
        self,
        pipeline_id: str | None = None,
        trigger: str | None = None,
    ) -> ExecutionRun:
        run = ExecutionRun(
            pipeline_id=pipeline_id,
            trigger=trigger,
            status=ExecutionRunStatus.PENDING,
            heartbeat_at=datetime.now(timezone.utc),
        )
        self._session.add(run)
        self._session.commit()
        return run

    def get_run(self, run_id: str) -> ExecutionRun | None:
        stmt = select(ExecutionRun).where(ExecutionRun.id == run_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def list_runs(
        self,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ExecutionRun]:
        stmt = select(ExecutionRun).order_by(ExecutionRun.started_at.desc())
        if status:
            stmt = stmt.where(ExecutionRun.status == status)
        stmt = stmt.offset(offset).limit(limit)
        return list(self._session.execute(stmt).scalars().all())

    def find_stale_runs(
        self, stale_minutes: int = 60, status_filter: str | None = None
    ) -> list[ExecutionRun]:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
        stmt = select(ExecutionRun).where(
            ExecutionRun.heartbeat_at < cutoff,
            ExecutionRun.status.in_([
                ExecutionRunStatus.PENDING,
                ExecutionRunStatus.RUNNING,
            ]),
        )
        if status_filter:
            stmt = stmt.where(ExecutionRun.status == status_filter)
        return list(self._session.execute(stmt).scalars().all())

    def force_release_run(self, run_id: str) -> ExecutionRun | None:
        run = self.get_run(run_id)
        if run is None:
            return None
        if run.status not in (ExecutionRunStatus.PENDING, ExecutionRunStatus.RUNNING):
            return None
        run.status = ExecutionRunStatus.RELEASED
        run.updated_at = datetime.now(timezone.utc)
        self._session.commit()
        return run

    def force_release_stale_runs(
        self, stale_minutes: int = 60
    ) -> list[ExecutionRun]:
        stale_runs = self.find_stale_runs(stale_minutes=stale_minutes)
        released: list[ExecutionRun] = []
        now = datetime.now(timezone.utc)
        for run in stale_runs:
            run.status = ExecutionRunStatus.RELEASED
            run.updated_at = now
            released.append(run)
        if released:
            self._session.commit()
        return released

    async def list_runs_async(
        self,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ExecutionRun]:
        s = cast(AsyncSession, self._session)
        stmt = select(ExecutionRun).order_by(ExecutionRun.started_at.desc())
        if status:
            stmt = stmt.where(ExecutionRun.status == status)
        stmt = stmt.offset(offset).limit(limit)
        result = await s.execute(stmt)
        return list(result.scalars().all())

    async def create_run_async(
        self,
        pipeline_id: str | None = None,
        trigger: str | None = None,
    ) -> ExecutionRun:
        s = cast(AsyncSession, self._session)
        run = ExecutionRun(
            pipeline_id=pipeline_id,
            trigger=trigger,
            status=ExecutionRunStatus.PENDING,
            heartbeat_at=datetime.now(timezone.utc),
        )
        s.add(run)
        await s.commit()
        return run

    async def get_run_async(self, run_id: str) -> ExecutionRun | None:
        s = cast(AsyncSession, self._session)
        stmt = select(ExecutionRun).where(ExecutionRun.id == run_id)
        result = await s.execute(stmt)
        return result.scalar_one_or_none()

    async def force_release_run_async(self, run_id: str) -> ExecutionRun | None:
        s = cast(AsyncSession, self._session)
        stmt = select(ExecutionRun).where(ExecutionRun.id == run_id)
        result = await s.execute(stmt)
        run = result.scalar_one_or_none()
        if run is None:
            return None
        if run.status not in (ExecutionRunStatus.PENDING, ExecutionRunStatus.RUNNING):
            return None
        run.status = ExecutionRunStatus.RELEASED
        run.updated_at = datetime.now(timezone.utc)
        await s.commit()
        return run

    async def force_release_stale_runs_async(
        self, stale_minutes: int = 60
    ) -> int:
        s = cast(AsyncSession, self._session)
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
        stmt = (
            select(ExecutionRun)
            .where(
                ExecutionRun.heartbeat_at < cutoff,
                ExecutionRun.status.in_([
                    ExecutionRunStatus.PENDING,
                    ExecutionRunStatus.RUNNING,
                ]),
            )
        )
        result = await s.execute(stmt)
        stale_runs = result.scalars().all()
        now = datetime.now(timezone.utc)
        for run in stale_runs:
            run.status = ExecutionRunStatus.RELEASED
            run.updated_at = now
        if stale_runs:
            await s.commit()
        return len(stale_runs)

    @staticmethod
    def _run_to_dict(run: ExecutionRun) -> dict[str, Any]:
        return {
            "id": run.id,
            "pipeline_id": run.pipeline_id,
            "status": run.status,
            "trigger": run.trigger,
            "started_at": str(run.started_at),
            "updated_at": str(run.updated_at),
            "heartbeat_at": str(run.heartbeat_at) if run.heartbeat_at else None,
            "error_message": run.error_message,
        }
