"""Auto-bump version in pyproject.toml based on CI_COMMIT_MESSAGE.

Runs after successful main-push. Bumps patch by default,
minor on feat: commits, major on BREAKING CHANGE.
Commits with [skip ci] in the message and pushes to main with a tag.
"""

import os
import pathlib
import re
import subprocess
import sys

import tomllib


def sh(cmd: str) -> int:
    print(f"+ {cmd}")
    res = subprocess.run(cmd, shell=True, check=False)
    if res.returncode:
        print(f"exited {res.returncode}: {cmd}", file=sys.stderr)
    return res.returncode


def main() -> int:
    no_push = "--no-push" in sys.argv
    push_only = "--push-only" in sys.argv
    data = pathlib.Path("pyproject.toml").read_text()
    cfg = tomllib.loads(data)
    # homelab uses [tool.poetry] not [project]
    old_ver = cfg["tool"]["poetry"]["version"]
    parts = [int(x) for x in old_ver.split(".")]
    msg = os.environ.get("CI_COMMIT_MESSAGE", "")

    if re.search(r"BREAKING CHANGE|^feat(\(.+\))?!:", msg, re.IGNORECASE):
        bump_type = "major"
        parts = [parts[0] + 1, 0, 0]
    elif re.search(r"^feat(\(.+\))?:", msg, re.IGNORECASE):
        bump_type = "minor"
        parts = [parts[0], parts[1] + 1, 0]
    else:
        bump_type = "patch"
        parts[2] += 1

    new_ver = ".".join(str(p) for p in parts)

    repo_owner = os.environ.get("CI_REPO_OWNER", "HomeLab")
    repo_name = os.environ.get("CI_REPO_NAME", "homelab")
    token = os.environ.get("GITEA_TOKEN", "")
    if token:
        remote_url = f"https://token:{token}@github.com/macmattes-homelab/{repo_owner}/{repo_name}.git"
    else:
        remote_url = f"https://github.com/macmattes-homelab/{repo_owner}/{repo_name}.git"

    sh('git config --global user.email "woodpecker@example.com"')
    sh('git config --global user.name "Woodpecker CI"')

    sh(f"git remote add bump-origin {remote_url}")
    sh("git fetch bump-origin main")

    try:
        result = subprocess.run(
            ["git", "show", "FETCH_HEAD:pyproject.toml"],
            capture_output=True, text=True, check=True,
        )
        remote_cfg = tomllib.loads(result.stdout)
        remote_ver = remote_cfg["tool"]["poetry"]["version"]
        remote_parts = [int(x) for x in remote_ver.split(".")]
        if remote_parts >= parts:
            print(f"Remote already at {remote_ver} >= {new_ver}, skipping bump")
            return 0
    except Exception as e:  # noqa: BLE001  # Best-Effort: Remote-Check optional, Bump trotzdem fortsetzen
        print(f"Cannot check remote version: {e}, proceeding")

    new_data = re.sub(
        r'(version\s*=\s*)"[^"]*"', rf'\1"{new_ver}"', data, count=1
    )
    pathlib.Path("pyproject.toml").write_text(new_data)
    print(f"Bump: {bump_type} ({old_ver} -> {new_ver})")

    sh("git add pyproject.toml")

    rc = sh("git diff --cached --quiet")
    if rc == 0:
        print("pyproject.toml unchanged - no commit")
        return 0

    sh(f'git commit -m "chore: bump version to {new_ver} [skip ci]"')
    sh(f'git tag "v{new_ver}"')

    rc = sh("git merge-base --is-ancestor HEAD FETCH_HEAD")
    if rc == 0:
        print("Our commit is already part of remote main, nothing to push")
        return 0

    sh("git rebase FETCH_HEAD")

    if no_push:
        print(f"Version {new_ver} bumped locally (skipping push)")
        return 0

    if push_only:
        data = pathlib.Path("pyproject.toml").read_text()
        cfg = tomllib.loads(data)
        ver = cfg["tool"]["poetry"]["version"]
        print(f"Pushing version {ver}...")
        rc = sh("git push bump-origin HEAD:main --tags")
        return rc

    print(f"Push version {new_ver} via HTTPS ...")
    rc = sh("git push bump-origin HEAD:main --tags")
    return rc


if __name__ == "__main__":
    sys.exit(main())
