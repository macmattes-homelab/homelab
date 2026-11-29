#!/usr/bin/env python3
"""Räumt die Gitea-PyPI-Pakete des Homelab-Kerns auf.

Behält je Paket die neuesten ``--keep`` Release-Versionen (nach Push-Zeit) und
löscht ältere — sowie alle Dev-Versionen (``0.0.0.devXXX``).

Usage:
    GITEA_TOKEN=... python3 scripts/cleanup_packages.py --dry-run --keep 10
    GITEA_TOKEN=... python3 scripts/cleanup_packages.py --apply  --keep 10

Env:
    GITEA_URL   (default: https://github.com/macmattes-homelab)
    PKG_OWNER   (default: HomeLab)
    PKG_NAME    (default: homelab)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

GITEA_URL = os.environ.get("GITEA_URL", "https://github.com/macmattes-homelab").rstrip("/")
OWNER = os.environ.get("PKG_OWNER", "HomeLab")
NAME = os.environ.get("PKG_NAME", "homelab")
PAGE_SIZE = 50


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"token {token}", "Accept": "application/json"}


def _is_dev(version: str) -> bool:
    return "dev" in version or version.startswith("0.0.0")


def list_versions(token: str) -> list[dict]:
    versions: list[dict] = []
    page = 1
    while True:
        url = (
            f"{GITEA_URL}/api/v1/packages/{OWNER}?type=pypi"
            f"&q={NAME}&limit={PAGE_SIZE}&page={page}"
        )
        req = urllib.request.Request(url, headers=_headers(token))
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
        if not isinstance(data, list) or not data:
            break
        versions.extend(p for p in data if p.get("name") == NAME)
        if len(data) < PAGE_SIZE:
            break
        page += 1
    return versions


def delete_version(token: str, version: str) -> bool:
    url = f"{GITEA_URL}/api/v1/packages/{OWNER}/pypi/{NAME}/{version}"
    req = urllib.request.Request(url, headers=_headers(token), method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=30):
            return True
    except urllib.error.HTTPError as e:
        print(f"  ✗ {version}: HTTP {e.code} {e.read().decode()[:120]}")
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Gitea-PyPI-Paket-Cleanup")
    parser.add_argument("--keep", type=int, default=10, help="neueste N behalten")
    parser.add_argument("--apply", action="store_true", help="wirklich löschen")
    parser.add_argument("--dry-run", action="store_true", help="nur anzeigen (default)")
    args = parser.parse_args()
    dry_run = not args.apply

    token = os.environ.get("GITEA_TOKEN", "")
    if not token:
        print("❌ GITEA_TOKEN nicht gesetzt")
        return 1

    versions = list_versions(token)
    if not versions:
        print("Keine Versionen gefunden")
        return 0
    # Neueste zuerst (API liefert bereits sortiert, hier defensiv nach Zeit).
    versions.sort(key=lambda v: v.get("created_at", ""), reverse=True)

    release = [v for v in versions if not _is_dev(v["version"])]
    dev = [v for v in versions if _is_dev(v["version"])]
    to_delete = [v["version"] for v in release[args.keep:]] + [v["version"] for v in dev]

    print(f"📦 {OWNER}/pypi/{NAME}: {len(versions)} Versionen "
          f"({len(release)} release, {len(dev)} dev)")
    print(f"   behalten: {args.keep} neueste release — {[v['version'] for v in release[:args.keep]]}")
    if not to_delete:
        print("   nichts zu löschen ✅")
        return 0
    print(f"   zu löschen: {len(to_delete)} — {to_delete}")

    if dry_run:
        print("\nDRY-RUN — nichts gelöscht. --apply zum Löschen.")
        return 0

    deleted = failed = 0
    for version in to_delete:
        if delete_version(token, version):
            deleted += 1
            print(f"  ✓ {version}")
        else:
            failed += 1
    print(f"\nErgebnis: {deleted} gelöscht, {failed} Fehler")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
