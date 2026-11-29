#!/usr/bin/env python3
"""CI script: build pipeline DAG and persist to database (PostgreSQL via Vault or SQLite fallback)."""
import asyncio
import json
import os
import sys

sys.path.insert(0, "src")

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from homelab.pipelines.db import Base
from homelab.pipelines.graph import DagBuilder
from homelab.pipelines.persist import PipelineService

PIPELINES_DIR = os.environ.get("BUILD_DAG_PIPELINES_DIR", "tests/ci-pipeline")
ORG = os.environ.get("CI_REPO_OWNER", "unknown")
REPO = os.environ.get("CI_REPO_NAME", "unknown")
BRANCH = os.environ.get("CI_COMMIT_BRANCH", "main")


def _load_secrets() -> None:
    secrets_path = "secrets.env"
    if not os.path.exists(secrets_path):
        print("INFO: secrets.env not found — no Vault secrets loaded")
        return
    with open(secrets_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                value = value.strip('"').strip("'")
                os.environ[key] = value
    print("INFO: Loaded secrets from secrets.env")


def _build_dag():
    builder = DagBuilder()
    builder.add_path(PIPELINES_DIR)
    dag = builder.build()
    print("DAG built:", dag.to_json())
    return dag


def _run_sync(db_url: str) -> None:
    engine = create_engine(db_url, echo=False)
    Base.metadata.create_all(engine)
    _Session = sessionmaker(bind=engine)
    session = _Session()
    try:
        dag = _build_dag()
        service = PipelineService(session)
        result = service.store_dag(dag=dag, org=ORG, repo=REPO, branch=BRANCH)
        output = json.dumps(
            {"dag_id": str(result.id), "org": ORG, "repo": REPO, "branch": BRANCH},
            indent=2,
        )
        print(output)
    finally:
        session.close()
        engine.dispose()


async def _run_async(db_url: str) -> None:
    engine = create_async_engine(db_url, echo=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async_session = async_sessionmaker(bind=engine, class_=AsyncSession)
        async with async_session() as session:
            dag = _build_dag()
            service = PipelineService(session)
            result = await service.store_dag_async(
                dag=dag, org=ORG, repo=REPO, branch=BRANCH
            )
            output = json.dumps(
                {"dag_id": str(result.id), "org": ORG, "repo": REPO, "branch": BRANCH},
                indent=2,
            )
            print(output)
    finally:
        await engine.dispose()


def main() -> None:
    db_url = os.environ.get("HOMELAB_DATABASE_URL", "")
    if db_url and ("postgresql" in db_url or "postgres" in db_url):
        print(f"Using PostgreSQL database (async): {db_url}")
        asyncio.run(_run_async(db_url))
    else:
        fallback = db_url or "sqlite:////tmp/build-dag.db"
        print(f"Using SQLite database (sync): {fallback}")
        _run_sync(fallback)


if __name__ == "__main__":
    _load_secrets()
    main()
