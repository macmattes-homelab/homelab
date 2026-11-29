from __future__ import annotations

import json

import typer

from homelab.connect.woodpecker.client import WoodpeckerClient
from homelab.monitor.ci import CiMonitor

app = typer.Typer(help="Woodpecker CI monitoring and management")


def _get_client() -> WoodpeckerClient:
    return WoodpeckerClient.from_env()


@app.command()
def repos(
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    client = _get_client()
    all_repos = client.list_repos()
    if json_out:
        typer.echo(json.dumps(all_repos, indent=2, default=str))
    else:
        typer.echo(f"Repos ({len(all_repos)}):")
        for r in all_repos:
            name = r.get("name", r.get("full_name", "?"))
            rid = r.get("id", "?")
            typer.echo(f"  [{rid}] {name}")


@app.command()
def pipelines(
    repo_id: str = typer.Argument(..., help="Repository ID"),
    branch: str | None = typer.Option(None, "--branch", "-b", help="Filter by branch"),
    limit: int = typer.Option(10, "--limit", "-n", help="Number of pipelines"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    client = _get_client()
    result = client.list_pipelines(repo_id, branch=branch, per_page=limit)
    if json_out:
        typer.echo(json.dumps(result, indent=2, default=str))
    else:
        typer.echo(f"Pipelines for repo [{repo_id}] (last {len(result)}):")
        for p in result:
            num = p.get("number", "?")
            status = p.get("status", "?")
            branch_val = p.get("branch", "?")
            typer.echo(f"  #{num} [{status}] {branch_val}")


@app.command()
def check(
    repo_id: str = typer.Argument(..., help="Repository ID"),
    branch: str = typer.Option("main", "--branch", "-b", help="Branch to check"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    client = _get_client()
    latest = client.get_latest_pipeline(repo_id, branch=branch)
    if latest is None:
        typer.echo(f"No pipelines found for repo [{repo_id}] branch [{branch}]")
        raise typer.Exit(code=0)
    num = latest.get("number", "?")
    status = latest.get("status", "?")
    if json_out:
        typer.echo(json.dumps(latest, indent=2, default=str))
    else:
        typer.echo(f"Pipeline #{num} on {branch}: [{status}]")
    if status != "success":
        raise typer.Exit(code=1)


@app.command()
def diagnose(
    repo_id: str = typer.Argument(..., help="Repository ID"),
    pipeline_number: int = typer.Argument(..., help="Pipeline number"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    client = _get_client()
    detail = client.get_pipeline(repo_id, pipeline_number)
    status = detail.get("status", "?")
    typer.echo(f"Pipeline #{pipeline_number} status: {status}")
    failed_steps = client.get_failed_step_logs(repo_id, pipeline_number)
    if not failed_steps:
        typer.echo("No failed steps found.")
        return
    for fs in failed_steps:
        typer.echo(f"\nFailed step: {fs['name']} (pid={fs['pid']})")
        logs = fs.get("logs", "")
        if logs:
            snippet = logs[-2000:]
            typer.echo("Logs (last 2000 chars):")
            typer.echo(snippet)
    if json_out:
        result = {
            "pipeline": detail,
            "failed_steps": failed_steps,
        }
        typer.echo(json.dumps(result, indent=2, default=str))


@app.command()
def secrets(
    repo_id: str = typer.Argument(..., help="Repository ID"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    client = _get_client()
    all_secrets = client.list_secrets(repo_id)
    if json_out:
        typer.echo(json.dumps(all_secrets, indent=2, default=str))
    else:
        typer.echo(f"Secrets for repo [{repo_id}] ({len(all_secrets)}):")
        for s in all_secrets:
            name = s.get("name", "?")
            events = ", ".join(s.get("events", []))
            typer.echo(f"  {name}  events=[{events}]")


@app.command()
def secret_events(
    repo_id: str = typer.Argument(..., help="Repository ID"),
    secret_name: str = typer.Argument(..., help="Secret name"),
    add_events: str = typer.Option(
        "cron", "--add", "-a", help="Comma-separated events to add"
    ),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    client = _get_client()
    additional = [e.strip() for e in add_events.split(",") if e.strip()]
    result = client.enable_secret_for_events(repo_id, secret_name, additional)
    merged_events = result.get("events", [])
    if json_out:
        typer.echo(json.dumps(result, indent=2, default=str))
    else:
        typer.echo(f"Secret {secret_name} updated. events=[{', '.join(merged_events)}]")


@app.command()
def restart(
    repo_id: str = typer.Argument(..., help="Repository ID"),
    pipeline_number: int = typer.Argument(..., help="Pipeline number"),
    confirm: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    if not confirm:
        typer.confirm(
            f"Restart pipeline #{pipeline_number} for repo [{repo_id}]?",
            abort=True,
        )
    client = _get_client()
    ok = client.restart_pipeline(repo_id, pipeline_number)
    if ok:
        typer.echo(f"Pipeline #{pipeline_number} restart triggered.")
    else:
        typer.echo(f"Failed to restart pipeline #{pipeline_number}.", err=True)
        raise typer.Exit(code=1)


@app.command()
def monitor(
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    monitor_inst = CiMonitor.from_env()
    status = monitor_inst.get_status()

    if json_out:
        data = {
            "timestamp": status.timestamp,
            "healthy": status.healthy,
            "summary": status.summary,
            "agents": {
                "total": status.agents.total,
                "alive": status.agents.alive,
                "stale": status.agents.stale,
                "error": status.agents.error,
            },
            "repos": [
                {
                    "name": r.name,
                    "repo_id": r.repo_id,
                    "error": r.error,
                    "latest_pipeline": {
                        "number": r.latest_pipeline.number,
                        "status": r.latest_pipeline.status,
                        "event": r.latest_pipeline.event,
                        "branch": r.latest_pipeline.branch,
                    } if r.latest_pipeline else None,
                    "pending_count": r.pending_count,
                    "running_count": r.running_count,
                    "failure_count": r.failure_count,
                }
                for r in status.repos
            ],
        }
        typer.echo(json.dumps(data, indent=2, default=str))
        return

    typer.echo(f"\nWoodpecker CI Monitor — {status.timestamp}")
    typer.echo(f"Health: {'OK' if status.healthy else 'ISSUES'}")
    typer.echo(f"Summary: {status.summary}")
    typer.echo("")

    typer.echo("Agents:")
    if status.agents.error:
        typer.echo(f"  Error: {status.agents.error}")
    else:
        typer.echo(f"  Total: {status.agents.total} | Alive: {status.agents.alive} | Stale: {status.agents.stale}")
        for a in status.agents.agents:
            icon = {"alive": "OK", "stale": "STALE", "unknown": "?"}.get(a.status, "?")
            typer.echo(f"  [{icon}] {a.name} (id={a.id})")
            if a.last_contact_seconds_ago is not None:
                typer.echo(f"       last_contact: {a.last_contact_seconds_ago:.0f}s ago")
            if a.capacity is not None:
                typer.echo(f"       capacity: {a.capacity}")

    typer.echo("")
    typer.echo("Repos:")
    for r in status.repos:
        if r.error:
            typer.echo(f"  [ERR] {r.name}: {r.error}")
            continue
        if r.latest_pipeline:
            icon = {"success": "OK", "failure": "FAIL", "error": "ERR", "running": "RUN"}.get(
                r.latest_pipeline.status, "?"
            )
            typer.echo(f"  [{icon}] {r.name} (#{r.latest_pipeline.number} {r.latest_pipeline.status})")
        else:
            typer.echo(f"  [--] {r.name}: no pipelines")
        typer.echo(f"       pending={r.pending_count} running={r.running_count} failures={r.failure_count}")

    if not status.healthy:
        raise typer.Exit(code=1)
