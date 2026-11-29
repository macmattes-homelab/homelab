from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from homelab.connect.woodpecker.client import WoodpeckerClient

_log = logging.getLogger("homelab.monitor.ci")

MONITORED_REPOS = [
    {"name": "homelab", "owner": "HomeLab"},
    {"name": "homelab-frontend", "owner": "HomeLab"},
    {"name": "homelab-template", "owner": "HomeLab"},
]

AGENT_STALE_SECONDS = 300
PIPELINE_STUCK_SECONDS = 300


@dataclass
class AgentInfo:
    id: str
    name: str
    status: str
    last_contact_seconds_ago: float | None
    last_work_seconds_ago: float | None
    capacity: int | None


@dataclass
class AgentHealth:
    agents: list[AgentInfo] = field(default_factory=list)
    total: int = 0
    alive: int = 0
    stale: int = 0
    error: str | None = None


@dataclass
class PipelineInfo:
    number: int
    status: str
    event: str
    branch: str
    created_at: float
    started_at: float | None = None
    finished_at: float | None = None
    author: str | None = None
    message: str | None = None


@dataclass
class RepoStatus:
    name: str
    owner: str
    repo_id: str | None
    latest_pipeline: PipelineInfo | None
    pending_count: int
    running_count: int
    failure_count: int
    recent_pipelines: list[PipelineInfo]
    error: str | None = None


@dataclass
class CiStatus:
    timestamp: str
    repos: list[RepoStatus]
    agents: AgentHealth
    healthy: bool
    summary: str


class CiMonitor:
    def __init__(self, woodpecker: WoodpeckerClient, repos: list[dict] | None = None):
        self.woodpecker = woodpecker
        self.repos = repos or MONITORED_REPOS
        self._repo_id_cache: dict[str, str] | None = None

    def resolve_repo_ids(self) -> dict[str, str]:
        if self._repo_id_cache is not None:
            return self._repo_id_cache
        repos = self.woodpecker.list_repos()
        mapping: dict[str, str] = {}
        for r in repos:
            name = r.get("name", "")
            rid = str(r.get("id", ""))
            if name and rid:
                mapping[name] = rid
        self._repo_id_cache = mapping
        _log.info("Resolved %d repo(s) from Woodpecker API", len(mapping))
        return mapping

    def get_status(self) -> CiStatus:
        errors: list[str] = []
        try:
            agents = self.get_agent_health()
        except Exception as e:  # noqa: BLE001  # Health-Check darf Gesamtstatus nicht abreißen, wird geloggt
            _log.error("Agent health check failed: %s", e)
            agents = AgentHealth(error=str(e))
            errors.append(f"agent_check: {e}")

        repo_statuses: list[RepoStatus] = []
        try:
            repo_statuses = self.get_all_repo_statuses()
        except Exception as e:  # noqa: BLE001  # Repo-Check darf Gesamtstatus nicht abreißen, wird geloggt
            _log.error("Repo status check failed: %s", e)
            errors.append(f"repo_check: {e}")

        all_ok = (
            agents.error is None
            and agents.stale == 0
            and len(errors) == 0
            and all(
                rs.error is None and (rs.latest_pipeline is None or rs.latest_pipeline.status == "success")
                for rs in repo_statuses
            )
        )

        summary_parts = []
        if agents.error:
            summary_parts.append("agent-api-error")
        elif agents.stale > 0:
            summary_parts.append(f"{agents.stale}/{agents.total} agents stale")
        else:
            summary_parts.append(f"{agents.alive}/{agents.total} agents ok")

        for err in errors:
            summary_parts.append(f"error:{err}")

        for rs in repo_statuses:
            if rs.error:
                summary_parts.append(f"{rs.name}:error")
            elif rs.latest_pipeline:
                summary_parts.append(f"{rs.name}:{rs.latest_pipeline.status}")
            else:
                summary_parts.append(f"{rs.name}:no-pipelines")

        summary = " | ".join(summary_parts)

        return CiStatus(
            timestamp=datetime.now(UTC).isoformat(),
            repos=repo_statuses,
            agents=agents,
            healthy=len(errors) == 0 and all_ok,
            summary=summary,
        )

    def get_all_repo_statuses(self) -> list[RepoStatus]:
        id_map = self.resolve_repo_ids()
        results: list[RepoStatus] = []
        for repo in self.repos:
            name = repo["name"]
            owner = repo["owner"]
            rid = id_map.get(name)
            if rid is None:
                results.append(RepoStatus(
                    name=name, owner=owner, repo_id=None,
                    latest_pipeline=None, pending_count=0,
                    running_count=0, failure_count=0,
                    recent_pipelines=[],
                    error=f"No Woodpecker ID found for '{name}'",
                ))
                continue
            try:
                results.append(self.get_repo_status(name, owner, rid))
            except Exception as e:  # noqa: BLE001  # einzelnes Repo darf Schleife nicht abreißen, wird geloggt
                _log.error("Status check failed for %s: %s", name, e)
                results.append(RepoStatus(
                    name=name, owner=owner, repo_id=rid,
                    latest_pipeline=None, pending_count=0,
                    running_count=0, failure_count=0,
                    recent_pipelines=[], error=str(e),
                ))
        return results

    def get_repo_status(self, name: str, owner: str, repo_id: str) -> RepoStatus:
        pipelines = self.woodpecker.list_all_pipelines(repo_id, page=1, per_page=25)

        pending = 0
        running = 0
        failures = 0
        recent: list[PipelineInfo] = []

        for p in pipelines:
            status = p.get("status", "")
            if status == "pending":
                pending += 1
            elif status == "running":
                running += 1
            elif status in ("failure", "error"):
                failures += 1

            recent.append(self._pipeline_to_info(p))

        latest = recent[0] if recent else None

        return RepoStatus(
            name=name, owner=owner, repo_id=repo_id,
            latest_pipeline=latest,
            pending_count=pending,
            running_count=running,
            failure_count=failures,
            recent_pipelines=recent[:10],
        )

    def get_agent_health(self) -> AgentHealth:
        agents_raw = self.woodpecker.list_agents()
        now = time.time()
        agents: list[AgentInfo] = []
        alive = 0
        stale = 0

        for a in agents_raw:
            agent_id = str(a.get("id", ""))
            name = a.get("name", f"agent-{agent_id}")
            last_contact = a.get("last_contact")
            last_work = a.get("last_work")
            capacity = a.get("capacity")

            contact_age: float | None = None
            work_age: float | None = None

            if last_contact is not None:
                contact_age = now - last_contact
                if contact_age < AGENT_STALE_SECONDS:
                    status = "alive"
                    alive += 1
                else:
                    status = "stale"
                    stale += 1
            else:
                status = "unknown"

            if last_work is not None:
                work_age = now - last_work

            agents.append(AgentInfo(
                id=agent_id, name=name, status=status,
                last_contact_seconds_ago=contact_age,
                last_work_seconds_ago=work_age,
                capacity=capacity,
            ))

        return AgentHealth(
            agents=agents, total=len(agents),
            alive=alive, stale=stale,
        )

    def get_latest_pipeline_status(self, repo_name: str) -> str | None:
        id_map = self.resolve_repo_ids()
        rid = id_map.get(repo_name)
        if rid is None:
            return None
        latest = self.woodpecker.get_latest_pipeline(rid)
        if latest is None:
            return None
        return latest.get("status")

    def _pipeline_to_info(self, p: dict[str, Any]) -> PipelineInfo:
        return PipelineInfo(
            number=p.get("number", 0),
            status=p.get("status", "unknown"),
            event=p.get("event", ""),
            branch=p.get("branch", ""),
            created_at=p.get("created_at", 0),
            started_at=p.get("started_at"),
            finished_at=p.get("finished_at"),
            author=p.get("author", ""),
            message=p.get("message", ""),
        )

    @classmethod
    def from_env(cls, repos: list[dict] | None = None) -> CiMonitor:
        return cls(woodpecker=WoodpeckerClient.from_env(), repos=repos)


@dataclass
class CiRepoStatus:
    """Flacher Repo-Status für APIs (z. B. homelab-frontend)."""

    repo: str
    branch: str
    status: str
    last_run: str | None = None
    url: str = ""


def get_ci_status(repos: list[dict] | None = None) -> list[CiRepoStatus]:
    """Aktuellen CI-Status aller überwachten Repos als flache Liste.

    Fehler (Woodpecker nicht erreichbar, fehlende Credentials) werden pro
    Repo als Eintrag mit status="error" abgebildet, nicht als Exception.
    """
    try:
        status = CiMonitor.from_env(repos=repos).get_status()
    except Exception as e:  # noqa: BLE001  # Status-Endpunkt darf nicht abreißen
        _log.error("CI status check failed: %s", e)
        return [
            CiRepoStatus(
                repo=r.get("name", ""), branch="", status="error",
                last_run=None, url=str(e),
            )
            for r in (repos or MONITORED_REPOS)
        ]

    results: list[CiRepoStatus] = []
    for rs in status.repos:
        latest = rs.latest_pipeline
        if rs.error:
            results.append(CiRepoStatus(
                repo=rs.name, branch="", status="error",
                last_run=None, url=rs.error,
            ))
        elif latest is None:
            results.append(CiRepoStatus(
                repo=rs.name, branch="", status="no-pipelines",
                last_run=None, url="",
            ))
        else:
            last_run = (
                datetime.fromtimestamp(latest.finished_at, UTC).isoformat()
                if latest.finished_at
                else datetime.fromtimestamp(latest.created_at, UTC).isoformat()
            )
            results.append(CiRepoStatus(
                repo=rs.name, branch=latest.branch, status=latest.status,
                last_run=last_run, url="",
            ))
    return results
