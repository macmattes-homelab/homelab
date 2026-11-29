from __future__ import annotations

import time
from typing import Any

from homelab.monitor.portainer import (
    ContainerInfo,
    PortainerScanResult,
    PortainerStackMonitor,
    StackInfo,
    WoodpeckerAgentCheck,
)


class MockResponse:
    def __init__(self, json_data: Any, status_code: int = 200):
        self._json_data = json_data
        self.status_code = status_code

    def raise_for_status(self) -> None:
        pass

    def json(self) -> Any:
        return self._json_data


class TestDataclasses:
    def test_stack_info_defaults(self):
        s = StackInfo(id=1, name="homelab-base", status_label="running",
                      status_code=1, created_at=1000, type=2, endpoint_id=1)
        assert s.name == "homelab-base"
        assert s.violation is None

    def test_stack_info_with_violation(self):
        s = StackInfo(id=1, name="homelab-base", status_label="stopped",
                      status_code=2, created_at=1000, type=2, endpoint_id=1,
                      violation="Stack is stopped")
        assert s.violation == "Stack is stopped"

    def test_container_info(self):
        c = ContainerInfo(
            id="abc123def456", name="woodpecker-agent",
            image="codeberg.org/woodpecker-ci/woodpecker-agent:v3.14",
            stack_name="woodpecker", service_name="woodpecker-agent",
            state="running", status="Up 2 hours",
        )
        assert c.stack_name == "woodpecker"
        assert c.service_name == "woodpecker-agent"

    def test_woodpecker_agent_check_ok(self):
        wa = WoodpeckerAgentCheck(
            container_id="abc123", container_name="woodpecker-agent",
            image="codeberg.org/woodpecker-ci/woodpecker-agent:v3.14",
            stack_name="woodpecker", in_woodpecker_stack=True,
            correct_image_tag=True, correct_name_format=True,
        )
        assert wa.violation is None
        assert wa.in_woodpecker_stack is True

    def test_woodpecker_agent_check_rogue(self):
        wa = WoodpeckerAgentCheck(
            container_id="def456", container_name="woodpecker-agent-116",
            image="codeberg.org/woodpecker-ci/woodpecker-agent:next",
            stack_name=None, in_woodpecker_stack=False,
            correct_image_tag=False, correct_name_format=False,
            violation="Woodpecker agent 'woodpecker-agent-116' is NOT in the 'woodpecker' stack",
        )
        assert wa.violation is not None

    def test_portainer_scan_result_healthy(self):
        result = PortainerScanResult(
            timestamp="2025-01-01T00:00:00",
            stacks=[], containers_total=0,
            woodpecker_agents=[], violations=[],
            healthy=True, summary="0 stacks",
        )
        assert result.healthy is True


class TestPortainerStackMonitor:
    def test_init(self, monkeypatch):
        mock_client = _mock_portainer_client(monkeypatch)
        monitor = PortainerStackMonitor(portainer=mock_client)
        assert monitor.portainer is not None

    def test_scan_all_healthy(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
            {"Id": 2, "Name": "homelab-frontend", "Status": 1, "CreationDate": now - 43200, "Type": 2, "EndpointId": 1},
        ], containers=[
            _make_container("c1", "woodpecker-agent", "codeberg.org/woodpecker-ci/woodpecker-agent:v3.14",
                            "woodpecker", "woodpecker-agent", "running"),
        ])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        assert result.healthy is True
        assert len(result.violations) == 0

    def test_scan_unauthorized_stack(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
            {"Id": 2, "Name": "homelab-frontend", "Status": 1, "CreationDate": now - 43200, "Type": 2, "EndpointId": 1},
            {"Id": 3, "Name": "rogue-stack", "Status": 1, "CreationDate": now - 1000, "Type": 2, "EndpointId": 1},
        ], containers=[])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        assert result.healthy is False
        types = [v["type"] for v in result.violations]
        assert "unauthorized_stack" in types

    def test_scan_wrong_naming_convention(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
            {"Id": 2, "Name": "wrong-name", "Status": 1, "CreationDate": now - 1000, "Type": 2, "EndpointId": 1},
        ], containers=[])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        violations_with = [v for v in result.violations if v.get("stack_name") == "wrong-name"]
        assert len(violations_with) >= 1
        assert "naming convention" in violations_with[0]["message"]

    def test_scan_stopped_stack(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 2, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], containers=[])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        assert result.healthy is False
        stopped = [v for v in result.violations if "stopped" in v["message"]]
        assert len(stopped) >= 1

    def test_scan_error_stack(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 3, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], containers=[])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        assert result.healthy is False
        error_v = [v for v in result.violations if "error" in v["message"]]
        assert len(error_v) >= 1

    def test_scan_rogue_woodpecker_agent_outside_stack(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], containers=[
            _make_container("r1", "woodpecker-agent-", "codeberg.org/woodpecker-ci/woodpecker-agent:next",
                            None, None, "running"),
            _make_container("r2", "woodpecker-agent-116", "codeberg.org/woodpecker-ci/woodpecker-agent:next",
                            None, None, "running"),
            _make_container("r3", "woodpecker-agent-118", "codeberg.org/woodpecker-ci/woodpecker-agent:next",
                            None, None, "running"),
        ])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        wp_violations = [v for v in result.violations if v["type"] == "woodpecker_agent"]
        assert len(wp_violations) >= 3
        assert result.healthy is False

    def test_scan_woodpecker_agent_wrong_tag(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "woodpecker", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], containers=[
            _make_container("w1", "woodpecker-agent", "codeberg.org/woodpecker-ci/woodpecker-agent:next",
                            "woodpecker", "woodpecker-agent", "running"),
        ])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        wp_violations = [v for v in result.violations if v["type"] == "woodpecker_agent"]
        assert len(wp_violations) >= 1
        assert "next" in wp_violations[0]["message"]

    def test_scan_woodpecker_agent_wrong_name(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "woodpecker", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], containers=[
            _make_container("w1", "woodpecker-agent-xyz", "codeberg.org/woodpecker-ci/woodpecker-agent:v3.14",
                            "woodpecker", "woodpecker-agent-xyz", "running"),
        ])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        wp_violations = [v for v in result.violations if v["type"] == "woodpecker_agent"]
        assert len(wp_violations) >= 1
        assert "irregular naming" in wp_violations[0]["message"].lower()

    def test_scan_missing_expected_stacks(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], containers=[])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        missing = [v for v in result.violations if v["type"] == "missing_expected_stack"]
        assert len(missing) >= 1
        assert "homelab-frontend" in missing[0]["message"]

    def test_scan_feature_stack_limit(self, monkeypatch):
        now = time.time()
        stacks = [{"Id": i, "Name": f"homelab-frontend-feature-{i}",
                   "Status": 1, "CreationDate": now - 1000, "Type": 2, "EndpointId": 1}
                  for i in range(12)]
        stacks.append({"Id": 99, "Name": "homelab-base", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1})
        mock_client = _mock_portainer_client(monkeypatch, stacks=stacks, containers=[])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        limit_v = [v for v in result.violations if v["type"] == "feature_stack_count"]
        assert len(limit_v) >= 1
        assert "exceeds limit" in limit_v[0]["message"]

    def test_scan_authorized_feature_stack(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
            {"Id": 2, "Name": "homelab-frontend", "Status": 1, "CreationDate": now - 43200, "Type": 2, "EndpointId": 1},
            {"Id": 3, "Name": "homelab-frontend-feature-myfeature", "Status": 1, "CreationDate": now - 1000, "Type": 2, "EndpointId": 1},
        ], containers=[])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        unauth = [v for v in result.violations if v["type"] == "unauthorized_stack"]
        assert len(unauth) == 0


class TestHelperMethods:
    def test_is_woodpecker_agent_name(self, monkeypatch):
        mock_client = _mock_portainer_client(monkeypatch)
        monitor = PortainerStackMonitor(portainer=mock_client)
        assert monitor._is_woodpecker_agent_name("woodpecker-agent") is True
        assert monitor._is_woodpecker_agent_name("woodpecker-agent-116") is True
        assert monitor._is_woodpecker_agent_name("nginx") is False
        assert monitor._is_woodpecker_agent_name("homelab-api") is False

    def test_extract_image_tag(self, monkeypatch):
        mock_client = _mock_portainer_client(monkeypatch)
        monitor = PortainerStackMonitor(portainer=mock_client)
        assert monitor._extract_image_tag("codeberg.org/woodpecker-ci/woodpecker-agent:v3.14") == "v3.14"
        assert monitor._extract_image_tag("codeberg.org/woodpecker-ci/woodpecker-agent:next") == "next"
        assert monitor._extract_image_tag("ghcr.io/macmattes-homelab/homelab-base-image:latest") == "latest"
        assert monitor._extract_image_tag("nginx:latest") == "latest"
        assert monitor._extract_image_tag("nginx") == "latest"

    def test_status_label(self, monkeypatch):
        mock_client = _mock_portainer_client(monkeypatch)
        monitor = PortainerStackMonitor(portainer=mock_client)
        assert monitor._status_label(0) == "unknown"
        assert monitor._status_label(1) == "running"
        assert monitor._status_label(2) == "stopped"
        assert monitor._status_label(3) == "error"
        assert monitor._status_label(99) == "code_99"


class TestEdgeCases:
    def test_scan_no_endpoints(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "homelab-base", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], endpoints=None)
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        assert result.containers_total == 0

    def test_scan_empty_stacks(self, monkeypatch):
        mock_client = _mock_portainer_client(monkeypatch, stacks=[], containers=[])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        assert len(result.stacks) == 0
        expected_missing = [v for v in result.violations if v["type"] == "missing_expected_stack"]
        assert len(expected_missing) == 2

    def test_scan_woodpecker_stack_with_healthy_agent(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "woodpecker", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], containers=[
            _make_container("ok1", "woodpecker-agent", "codeberg.org/woodpecker-ci/woodpecker-agent:v3.14",
                            "woodpecker", "woodpecker-agent", "running"),
        ])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        wp_agents = result.woodpecker_agents
        assert len(wp_agents) == 1
        assert wp_agents[0].violation is None
        assert wp_agents[0].in_woodpecker_stack is True
        assert wp_agents[0].correct_image_tag is True
        assert wp_agents[0].correct_name_format is True

    def test_scan_mixed_woodpecker_agents(self, monkeypatch):
        now = time.time()
        mock_client = _mock_portainer_client(monkeypatch, stacks=[
            {"Id": 1, "Name": "woodpecker", "Status": 1, "CreationDate": now - 86400, "Type": 2, "EndpointId": 1},
        ], containers=[
            _make_container("ok1", "woodpecker-agent", "codeberg.org/woodpecker-ci/woodpecker-agent:v3.14",
                            "woodpecker", "woodpecker-agent", "running"),
            _make_container("rk1", "woodpecker-agent-", "codeberg.org/woodpecker-ci/woodpecker-agent:next",
                            None, None, "running"),
            _make_container("rk2", "woodpecker-agent-116", "codeberg.org/woodpecker-ci/woodpecker-agent:next",
                            None, None, "running"),
        ])
        monitor = PortainerStackMonitor(portainer=mock_client)
        result = monitor.scan()
        ok_agents = [a for a in result.woodpecker_agents if a.violation is None]
        rogue_agents = [a for a in result.woodpecker_agents if a.violation is not None]
        assert len(ok_agents) == 1
        assert len(rogue_agents) == 2


def _make_client():
    from homelab.connect.portainer.client import PortainerClient
    return PortainerClient(url="http://localhost:9000", api_key="test-key")


def _mock_portainer_client(monkeypatch, stacks=None, containers=None, endpoints=None):
    if stacks is None:
        stacks = []
    if containers is None:
        containers = []
    if endpoints is None:
        endpoints = [{"Id": 1, "Name": "local"}]

    monkeypatch.setattr("requests.request", lambda *a, **kw: MockResponse([]))
    monkeypatch.setattr("homelab.connect.portainer.client.PortainerClient.list_stacks",
                        lambda self: stacks)
    monkeypatch.setattr("homelab.connect.portainer.client.PortainerClient.list_endpoints",
                        lambda self: endpoints)
    monkeypatch.setattr("homelab.connect.portainer.client.PortainerClient.list_containers",
                        lambda self, endpoint_id, **kw: containers)
    monkeypatch.setattr("homelab.connect.portainer.client.PortainerClient.get_stack",
                        lambda self, stack_id: {"Id": stack_id, "Name": "mock", "Status": 1})
    return _make_client()


def _make_container(cid: str, name: str, image: str,
                    stack_name: str | None, service_name: str | None,
                    state: str) -> dict:
    labels = {}
    if stack_name:
        labels["com.docker.compose.project"] = stack_name
    if service_name:
        labels["com.docker.compose.service"] = service_name
    return {
        "Id": cid,
        "Names": [f"/{name}"],
        "Image": image,
        "Labels": labels,
        "State": state,
        "Status": f"Up {state}",
    }
