from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from homelab.connect.portainer.client import PortainerClient

_log = logging.getLogger("homelab.monitor.portainer")

WOODPECKER_STACK_NAME = "woodpecker"
WOODPECKER_ALLOWED_IMAGE_TAG = "v3.14"
WOODPECKER_ALLOWED_AGENT_NAME = "woodpecker-agent"

AUTHORIZED_STACK_PATTERNS: list[re.Pattern] = [
    re.compile(r"^homelab-base$"),
    re.compile(r"^homelab-frontend$"),
    re.compile(r"^homelab-frontend-feature-.+$"),
]

FEATURE_STACK_PATTERN = re.compile(r"^homelab-frontend-feature-(.+)$")

STALE_FEATURE_DAYS = 7
MAX_FEATURE_STACKS = 10


@dataclass
class StackInfo:
    id: int
    name: str
    status_label: str
    status_code: int
    created_at: float
    type: int
    endpoint_id: int | None
    violation: str | None = None


@dataclass
class ContainerInfo:
    id: str
    name: str
    image: str
    stack_name: str | None
    service_name: str | None
    state: str
    status: str


@dataclass
class WoodpeckerAgentCheck:
    container_id: str
    container_name: str
    image: str
    stack_name: str | None
    in_woodpecker_stack: bool
    correct_image_tag: bool
    correct_name_format: bool
    violation: str | None = None


@dataclass
class PortainerScanResult:
    timestamp: str
    stacks: list[StackInfo]
    containers_total: int
    woodpecker_agents: list[WoodpeckerAgentCheck]
    violations: list[dict]
    healthy: bool
    summary: str


class PortainerStackMonitor:
    def __init__(self, portainer: PortainerClient):
        self.portainer = portainer

    def scan(self) -> PortainerScanResult:
        violations: list[dict] = []
        stack_infos: list[StackInfo] = []
        woodpecker_agents: list[WoodpeckerAgentCheck] = []

        stacks = self.portainer.list_stacks()
        endpoints = self.portainer.list_endpoints()
        endpoint_id = endpoints[0].get("Id") if endpoints else None

        containers: list[ContainerInfo] = []
        if endpoint_id:
            containers = self._list_containers_with_labels(endpoint_id)

        for s in stacks:
            info = self._analyze_stack(s)
            stack_infos.append(info)
            if info.violation:
                violations.append({
                    "stack_name": info.name,
                    "type": "stack_compliance",
                    "severity": self._classify_violation(info.violation),
                    "message": info.violation,
                })

        if endpoint_id:
            woodpecker_agents = self._check_woodpecker_agents(containers)
            for wa in woodpecker_agents:
                if wa.violation:
                    violations.append({
                        "stack_name": wa.stack_name,
                        "type": "woodpecker_agent",
                        "severity": "critical",
                        "message": wa.violation,
                        "container_id": wa.container_id[:12],
                        "container_name": wa.container_name,
                        "image": wa.image,
                    })

        extra_stacks = self._find_unauthorized_stacks(stack_infos)
        for name, reason in extra_stacks:
            violations.append({
                "stack_name": name,
                "type": "unauthorized_stack",
                "severity": "critical",
                "message": reason,
            })

        missing_expected = self._find_missing_expected_stacks(stack_infos)
        for name in missing_expected:
            violations.append({
                "stack_name": name,
                "type": "missing_expected_stack",
                "severity": "high",
                "message": f"Expected stack '{name}' not found in Portainer",
            })

        feature_stacks = [s for s in stack_infos if FEATURE_STACK_PATTERN.match(s.name)]
        if len(feature_stacks) > MAX_FEATURE_STACKS:
            violations.append({
                "stack_name": "feature-stacks",
                "type": "feature_stack_count",
                "severity": "warning",
                "message": f"{len(feature_stacks)} feature-branch stacks exceeds limit of {MAX_FEATURE_STACKS}",
            })

        healthy = len([v for v in violations if v.get("severity") in ("critical", "high")]) == 0
        summary = self._build_summary(stack_infos, woodpecker_agents, violations)

        return PortainerScanResult(
            timestamp=datetime.now(UTC).isoformat(),
            stacks=stack_infos,
            containers_total=len(containers),
            woodpecker_agents=woodpecker_agents,
            violations=violations,
            healthy=healthy,
            summary=summary,
        )

    def _analyze_stack(self, stack: dict) -> StackInfo:
        sid = stack.get("Id", 0)
        name = stack.get("Name", "?")
        status_code = stack.get("Status", 0)
        status_label = self._status_label(status_code)
        created_at = stack.get("CreationDate", 0)
        stack_type = stack.get("Type", 0)
        endpoint_id = stack.get("EndpointId")

        violation: str | None = None

        if status_code == 2:
            violation = f"Stack '{name}' is stopped"
        elif status_code == 3:
            violation = f"Stack '{name}' is in error state"

        if name != WOODPECKER_STACK_NAME and not re.match(r"^homelab-", name):
            violation = f"Stack '{name}' violates naming convention (must start with 'homelab-')"

        return StackInfo(
            id=sid, name=name, status_label=status_label,
            status_code=status_code, created_at=created_at,
            type=stack_type, endpoint_id=endpoint_id,
            violation=violation,
        )

    def _list_containers_with_labels(self, endpoint_id: int) -> list[ContainerInfo]:
        raw = self.portainer.list_containers(endpoint_id, all=True)
        result: list[ContainerInfo] = []
        for c in raw:
            cid = c.get("Id", "")[:12]
            names = c.get("Names", [])
            cname = names[0].lstrip("/") if names else "?"
            image = c.get("Image", "?")
            state = c.get("State", "?")
            status = c.get("Status", "?")
            labels = c.get("Labels", {}) or {}
            stack_name = labels.get("com.docker.compose.project")
            service_name = labels.get("com.docker.compose.service")
            result.append(ContainerInfo(
                id=cid, name=cname, image=image,
                stack_name=stack_name, service_name=service_name,
                state=state, status=status,
            ))
        return result

    def _check_woodpecker_agents(self, containers: list[ContainerInfo]) -> list[WoodpeckerAgentCheck]:
        agents: list[WoodpeckerAgentCheck] = []
        for c in containers:
            if not self._is_woodpecker_agent_name(c.name):
                continue
            in_stack = c.stack_name == WOODPECKER_STACK_NAME
            image_tag = self._extract_image_tag(c.image)
            correct_tag = image_tag == WOODPECKER_ALLOWED_IMAGE_TAG
            correct_name = c.service_name == WOODPECKER_ALLOWED_AGENT_NAME or c.name == WOODPECKER_ALLOWED_AGENT_NAME

            violation: str | None = None
            if not in_stack:
                violation = f"Woodpecker agent '{c.name}' is NOT in the '{WOODPECKER_STACK_NAME}' stack"
            elif not correct_tag:
                violation = f"Woodpecker agent '{c.name}' uses image tag '{image_tag}' instead of allowed '{WOODPECKER_ALLOWED_IMAGE_TAG}'"
            elif not correct_name:
                violation = f"Woodpecker agent '{c.name}' has irregular naming (expected '{WOODPECKER_ALLOWED_AGENT_NAME}')"

            agents.append(WoodpeckerAgentCheck(
                container_id=c.id,
                container_name=c.name,
                image=c.image,
                stack_name=c.stack_name,
                in_woodpecker_stack=in_stack,
                correct_image_tag=correct_tag,
                correct_name_format=correct_name,
                violation=violation,
            ))
        return agents

    def _is_woodpecker_agent_name(self, name: str) -> bool:
        return bool(re.match(r"^woodpecker-agent", name))

    def _extract_image_tag(self, image: str) -> str:
        if ":" in image:
            return image.rsplit(":", 1)[1]
        return "latest"

    def _find_unauthorized_stacks(self, stacks: list[StackInfo]) -> list[tuple[str, str]]:
        extra: list[tuple[str, str]] = []
        for s in stacks:
            if s.name == WOODPECKER_STACK_NAME:
                continue
            if any(p.match(s.name) for p in AUTHORIZED_STACK_PATTERNS):
                continue
            extra.append((s.name, f"Stack '{s.name}' is not in the authorized list"))
        return extra

    def _find_missing_expected_stacks(self, stacks: list[StackInfo]) -> list[str]:
        expected = {"homelab-base", "homelab-frontend"}
        present = {s.name for s in stacks}
        return [name for name in expected if name not in present]

    def _status_label(self, code: int) -> str:
        return {0: "unknown", 1: "running", 2: "stopped", 3: "error"}.get(code, f"code_{code}")

    def _classify_violation(self, message: str) -> str:
        msg_lower = message.lower()
        if "error" in msg_lower or "stopped" in msg_lower:
            return "high"
        if "naming convention" in msg_lower:
            return "medium"
        return "warning"

    def _build_summary(self, stacks: list[StackInfo], agents: list[WoodpeckerAgentCheck], violations: list[dict]) -> str:
        parts = [f"{len(stacks)} stacks"]
        running = sum(1 for s in stacks if s.status_code == 1)
        stopped = sum(1 for s in stacks if s.status_code == 2)
        error = sum(1 for s in stacks if s.status_code == 3)
        if running:
            parts.append(f"{running} running")
        if stopped:
            parts.append(f"{stopped} stopped")
        if error:
            parts.append(f"{error} error")

        wp_ok = sum(1 for a in agents if a.in_woodpecker_stack and a.correct_image_tag and a.correct_name_format)
        wp_rogue = len(agents) - wp_ok
        if agents:
            parts.append(f"{len(agents)} woodpecker agents ({wp_ok} ok, {wp_rogue} rogue)")

        if violations:
            by_severity: dict[str, int] = {}
            for v in violations:
                sev = v.get("severity", "unknown")
                by_severity[sev] = by_severity.get(sev, 0) + 1
            parts.append(f"{len(violations)} violations")
            for sev in ("critical", "high", "medium", "warning"):
                if sev in by_severity:
                    parts.append(f"{by_severity[sev]} {sev}")

        return " | ".join(parts)

    @classmethod
    def from_env(cls) -> PortainerStackMonitor:
        return cls(portainer=PortainerClient.from_env())
