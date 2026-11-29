from __future__ import annotations

import asyncio
import json

import typer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from homelab.env import get_env

from .graph import DagBuilder, VisualDagBuilder
from .persist import PipelineService
from .pipeline import Pipeline

app = typer.Typer(help="Pipeline orchestration for analysis repos")


@app.command("run")
def run_cmd(
    pipelines_dir: list[str] = typer.Argument(..., help="Path(s) to pipelines/ directory"),
    dag: bool = typer.Option(False, "--dag", help="Print DAG only"),
    step: str | None = typer.Option(None, "-s", "--step", help="Run step(s), comma-separated"),
    run_all: bool = typer.Option(False, "-r", "--run", help="Run all steps in DAG order"),
    deps: str = typer.Option(
        "exact", "-d", "--deps",
        help="Dependency resolution for --step: exact|upstream|downstream|both",
    ),
) -> None:
    flags = [bool(dag), bool(step), bool(run_all)]
    if sum(flags) != 1:
        raise typer.BadParameter("choose exactly one of: --dag, --step, --run")
    if deps not in ("exact", "upstream", "downstream", "both"):
        raise typer.BadParameter("--deps must be one of: exact, upstream, downstream, both")

    pipeline = Pipeline()
    for path in pipelines_dir:
        pipeline.add(path)

    if dag:
        pipeline.run(print_dag=True)
        return

    if step:
        steps = [name.strip() for name in step.split(",") if name.strip()]
        pipeline.run(steps=steps, deps=deps)
        return

    pipeline.run(run_all=True)


@app.command("build-dag")
def build_dag_cmd(
    pipelines_dir: str = typer.Argument(
        ..., help="Path to pipelines/ directory with step .py files"
    ),
    org: str = typer.Option(
        ..., "--org", "-o", help="Organization name for the DAG record"
    ),
    repo: str = typer.Option(
        ..., "--repo", "-r", help="Repository name for the DAG record"
    ),
    branch: str = typer.Option(
        "main", "--branch", "-b", help="Branch name for the DAG record"
    ),
    db_url: str | None = typer.Option(
        None, "--db-url", help="PostgreSQL async URL (default: from env HOMELAB_DATABASE_URL)"
    ),
    print_only: bool = typer.Option(
        False, "--print-only", help="Print the DAG JSON without persisting"
    ),
    visual: bool = typer.Option(
        False, "--visual", help="Build visual DAG with Dataset nodes for frontend visualization"
    ),
) -> None:
    if visual:
        builder = VisualDagBuilder()
        builder.add_path(pipelines_dir)
        dag = builder.build()
        dag_json = dag.to_json()
    else:
        builder = DagBuilder()
        builder.add_path(pipelines_dir)
        dag = builder.build()
        dag_json = dag.to_json()

    if print_only:
        typer.echo(dag_json)
        return

    url = db_url or get_env("HOMELAB_DATABASE_URL", required=False)
    if not url:
        host = get_env("HOMELAB_POSTGRES_HOST", "localhost")
        port = get_env("HOMELAB_POSTGRES_PORT", "5432")
        database = get_env("HOMELAB_POSTGRES_DATABASE", "homelab")
        username = get_env("HOMELAB_POSTGRES_USERNAME", "homelab")
        password = get_env("HOMELAB_POSTGRES_PASSWORD", "homelab")
        url = f"postgresql+asyncpg://{username}:{password}@{host}:{port}/{database}"

    async def _persist() -> str:
        engine = create_async_engine(url)
        async_session = async_sessionmaker(engine, class_=AsyncSession)
        async with async_session() as session:
            service = PipelineService(session)
            if visual:
                result = await service._store_visual_dag_async(dag=dag, org=org, repo=repo, branch=branch)
            else:
                result = await service.store_dag_async(dag=dag, org=org, repo=repo, branch=branch)
            return str(result.id)

    dag_id = asyncio.run(_persist())
    output = json.dumps({"dag_id": dag_id, "org": org, "repo": repo, "branch": branch, "dag": dag.to_dict()}, indent=2)
    typer.echo(output)
