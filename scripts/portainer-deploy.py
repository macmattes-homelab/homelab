#!/usr/bin/env python3
"""
Portainer deployment helper for homelab.

Supports create-or-update: creates the stack if it does not exist,
updates it if it already exists. After an update a restart is performed as
safety net. Portainer PUT mit PullImage=True redeploys nur, wenn sich
der Compose-Inhalt ändert (z.B. unterschiedlicher Image-Tag). Bei
identischem Tag (:latest) wird kein Redeploy ausgelöst, daher immer
einen eindeutigen --image-tag übergeben.

Features:
  - HTTP 500 retry with exponential backoff on stack create, update, and restart

Loads HOMELAB_PORTAINER_URL and HOMELAB_PORTAINER_API_KEY from:
  1. Environment variables
  2. HashiCorp Vault (requires VAULT_ADDR + VAULT_TOKEN or VAULT_ROLE_ID + VAULT_SECRET_ID in env)

Usage:
    python scripts/portainer-deploy.py --help
"""

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

VAULT_SECRET_PATHS = [
    "secret/data/homelab/dev"
]

STACK_NAME = "homelab-base"
REGISTRY_URL = "ghcr.io"


def vault_approle_login(addr: str, role_id: str, secret_id: str) -> str:
    url = f"{addr}/v1/auth/approle/login"
    data = json.dumps({"role_id": role_id, "secret_id": secret_id}).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode())["auth"]["client_token"]


def vault_get(addr: str, token: str, path: str) -> dict:
    url = f"{addr}/v1/{path}"
    req = urllib.request.Request(url, headers={"X-Vault-Token": token})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode())["data"]["data"]


def get_vault_token() -> tuple[str, str]:
    addr = os.getenv("VAULT_ADDR")
    token = os.getenv("VAULT_TOKEN")
    if token:
        return addr, token
    role_id = os.getenv("VAULT_ROLE_ID")
    secret_id = os.getenv("VAULT_SECRET_ID")
    if addr and role_id and secret_id:
        print("Using Vault AppRole authentication...")
        token = vault_approle_login(addr, role_id, secret_id)
        return addr, token
    return addr, None


def load_credentials() -> tuple[str, str]:
    portainer_url = os.getenv("HOMELAB_PORTAINER_URL")
    api_key = os.getenv("HOMELAB_PORTAINER_API_KEY")

    if portainer_url and api_key:
        print("Using Portainer credentials from environment")
        return portainer_url, api_key

    addr, token = get_vault_token()
    if not addr or not token:
        print("ERROR: No Portainer credentials in env and no Vault configured")
        print("Set HOMELAB_PORTAINER_URL + HOMELAB_PORTAINER_API_KEY or VAULT_ADDR + VAULT_ROLE_ID/VAULT_SECRET_ID")
        sys.exit(1)

    for path in VAULT_SECRET_PATHS:
        try:
            data = vault_get(addr, token, path)
            portainer_url = data.get("HOMELAB_PORTAINER_URL", portainer_url)
            api_key = data.get("HOMELAB_PORTAINER_API_KEY", api_key)
            if portainer_url and api_key:
                print(f"Loaded credentials from Vault path: {path}")
                break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            print(f"Vault HTTP {e.code} for {path}: {e.reason}")
        except Exception as e:  # noqa: BLE001  # Best-Effort: Fehler bei einem Vault-Pfad überspringen
            print(f"Vault error for {path}: {e}")

    if not portainer_url or not api_key:
        print("ERROR: Portainer credentials not found in Vault")
        print(f"Tried paths: {VAULT_SECRET_PATHS}")
        sys.exit(1)

    return portainer_url, api_key


def portainer_request(
    method: str, url: str, headers: dict, data: bytes | None = None, timeout: int = 30
) -> tuple[int, Any]:
    req = urllib.request.Request(url, method=method, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode()
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = body
            return resp.status, parsed
    except urllib.error.HTTPError as e:
        error_body = e.read().decode(errors="replace")
        print(f"  Portainer API HTTP {e.code} — {url}", file=sys.stderr)
        if error_body:
            print(f"  Response body: {error_body[:2000]}", file=sys.stderr)
        raise


def portainer_request_with_retry(
    method: str,
    url: str,
    headers: dict,
    data: bytes | None = None,
    timeout: int = 120,
    max_retries: int = 3,
    retry_delay: int = 5,
) -> tuple[int, Any]:
    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            return portainer_request(method, url, headers, data, timeout)
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt >= max_retries:
                raise
            print(f"  HTTP {e.code} on attempt {attempt}/{max_retries} — retrying in {retry_delay}s...", file=sys.stderr)
            time.sleep(retry_delay)
            retry_delay *= 2
            last_error = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt >= max_retries:
                raise
            err_detail = getattr(e, 'reason', None) or str(e)
            print(f"  {type(e).__name__}: {err_detail} on attempt {attempt}/{max_retries} — retrying in {retry_delay}s...", file=sys.stderr)
            time.sleep(retry_delay)
            retry_delay *= 2
            last_error = e
    if last_error is not None:
        raise last_error
    raise RuntimeError("Unexpected: no error in retry loop")


def find_stack_id(base_url: str, headers: dict, stack_name: str | None = None) -> int | None:
    target = stack_name or STACK_NAME
    _, stacks = portainer_request("GET", f"{base_url}/api/stacks", headers)
    if not isinstance(stacks, list):
        print(f"Unexpected Portainer response: {stacks}")
        return None
    for s in stacks:
        if s.get("Name") == target:
            return s.get("Id")
    return None


def find_endpoint_id(base_url: str, headers: dict) -> int:
    _, endpoints = portainer_request("GET", f"{base_url}/api/endpoints", headers)
    if not isinstance(endpoints, list) or not endpoints:
        print("ERROR: No Portainer endpoints found or unexpected response")
        sys.exit(1)
    ep_id = endpoints[0].get("Id")
    if not ep_id:
        print("ERROR: Portainer endpoint has no Id field")
        sys.exit(1)
    print(f"Using Portainer endpoint ID={ep_id}")
    return ep_id


def read_compose_file(path: str) -> str:
    if not os.path.isfile(path):
        print(f"ERROR: Compose file not found: {path}")
        sys.exit(1)
    with open(path) as f:
        content = f.read()
    print(f"Read compose file: {path} ({len(content)} bytes)")
    return content


def create_stack(
    base_url: str, headers: dict, endpoint_id: int, compose_content: str,
    stack_name: str | None = None, max_retries: int = 3,
    env_vars: dict[str, str] | None = None,
) -> int:
    name = stack_name or STACK_NAME
    payload: dict = {
        "Name": name,
        "StackFileContent": compose_content,
    }
    if env_vars:
        payload["Env"] = [{"name": k, "value": v} for k, v in env_vars.items()]
    body = json.dumps(payload).encode()
    print(f"Creating stack '{name}' ...")
    _, result = portainer_request_with_retry(
        "POST",
        f"{base_url}/api/stacks/create/standalone/string?endpointId={endpoint_id}&type=2",
        headers,
        data=body,
        timeout=60,
        max_retries=max_retries,
    )
    stack_id = result.get("Id")
    if not stack_id:
        print(f"ERROR: Stack created but no Id returned: {result}")
        sys.exit(1)
    print(f"Stack created: ID={stack_id}")
    return stack_id


def update_stack(
    base_url: str, headers: dict, stack_id: int, endpoint_id: int,
    compose_content: str, max_retries: int = 3,
    env_vars: dict[str, str] | None = None,
    registry_token: str | None = None,
) -> None:
    payload: dict = {
        "StackFileContent": compose_content,
        "PullImage": True,
    }
    if env_vars:
        payload["Env"] = [{"name": k, "value": v} for k, v in env_vars.items()]
    body = json.dumps(payload).encode()
    print(f"Updating stack ID={stack_id} ...")
    request_headers = dict(headers)
    if registry_token:
        registry_auth = json.dumps({
            "username": "token",
            "password": registry_token,
            "serveraddress": REGISTRY_URL,
        }).encode()
        request_headers["X-Registry-Auth"] = base64.b64encode(registry_auth).decode()
    _, _ = portainer_request_with_retry(
        "PUT",
        f"{base_url}/api/stacks/{stack_id}?endpointId={endpoint_id}&type=2",
        request_headers,
        data=body,
        timeout=300,
        max_retries=max_retries,
    )
    print("Stack updated")


def restart_stack(base_url: str, headers: dict, stack_id: int, endpoint_id: int, max_retries: int = 3) -> bool:
    print(f"Restarting stack ID={stack_id} with endpointId={endpoint_id} ...")
    try:
        _, _ = portainer_request_with_retry(
            "POST",
            f"{base_url}/api/stacks/{stack_id}/restart?endpointId={endpoint_id}",
            headers,
            timeout=120,
            max_retries=max_retries,
        )
        print("Stack restart initiated")
        return True
    except (urllib.error.HTTPError, urllib.error.URLError) as e:
        print(f"WARNING: Stack restart failed (non-fatal): {e}", file=sys.stderr)
        return False


def delete_stack(base_url: str, headers: dict, stack_id: int, endpoint_id: int, max_retries: int = 3) -> bool:
    print(f"Deleting stack ID={stack_id} with endpointId={endpoint_id} ...")
    try:
        _, _ = portainer_request_with_retry(
            "DELETE",
            f"{base_url}/api/stacks/{stack_id}?endpointId={endpoint_id}",
            headers,
            timeout=60,
            max_retries=max_retries,
        )
        print("Stack deleted successfully")
        return True
    except (urllib.error.HTTPError, urllib.error.URLError) as e:
        print(f"WARNING: Stack deletion failed (non-fatal): {e}", file=sys.stderr)
        return False


def test_connection(base_url: str, headers: dict) -> bool:
    try:
        status, stacks = portainer_request("GET", f"{base_url}/api/stacks", headers)
        if not isinstance(stacks, list):
            print(f"ERROR: Unexpected response from Portainer API: HTTP {status}")
            return False
        names = [s.get("Name", "?") for s in stacks]
        print(f"Connected to Portainer at {base_url}")
        print(f"Found {len(stacks)} stack(s): {names}")
        return True
    except urllib.error.HTTPError as e:
        print(f"ERROR: Portainer API HTTP {e.code}: {e.reason}")
        return False
    except urllib.error.URLError as e:
        print(f"ERROR: Cannot reach Portainer at {base_url}: {e.reason}")
        return False


def pull_image_on_host(
    base_url: str, headers: dict, endpoint_id: int,
    image: str, registry_token: str | None = None,
    registry_user: str | None = None,
) -> bool:
    if not registry_token:
        print("WARNING: No registry token — cannot pre-pull image, will rely on Portainer pull")
        return False
    registry_user = registry_user or os.getenv("REGISTRY_API_USER") or "token"
    registry_auth = json.dumps({
        "username": registry_user,
        "password": registry_token,
        "serveraddress": REGISTRY_URL,
    }).encode()
    auth_header = base64.b64encode(registry_auth).decode()
    pull_headers = {**headers, "X-Registry-Auth": auth_header}
    pull_url = (
        f"{base_url}/api/endpoints/{endpoint_id}/docker/images/create"
        f"?fromImage={image}"
    )
    print(f"Pre-pulling image '{image}' on Docker host via endpoint {endpoint_id} ...")
    try:
        req = urllib.request.Request(pull_url, method="POST", headers=pull_headers)
        with urllib.request.urlopen(req, timeout=900) as resp:
            resp.read()
        print(f"Image '{image}' pre-pulled successfully")
        return True
    except urllib.error.HTTPError as e:
        print(f"WARNING: Pre-pull failed: HTTP {e.code}", file=sys.stderr)
        return False
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"WARNING: Pre-pull failed (non-fatal): {e}", file=sys.stderr)
        return False


def _substitute_image_tag(compose: str, image_tag: str) -> str:
    return re.sub(
        r'(image:\s*ghcr\.io/macmattes-homelab/homelab-base-image):\S+',
        rf'\1:{image_tag}',
        compose,
    )


def _substitute_app_port(compose: str, app_port: str) -> str:
    return compose.replace("${HOMELAB_PORT:-8080}", app_port)


def _substitute_gitea_token(compose: str, token: str) -> str:
    if not token:
        return compose
    return compose.replace("${GITEA_TOKEN}", token)


def deploy(
    base_url: str, headers: dict, stack_file: str,
    max_retries: int = 3, stack_name: str | None = None,
    image_tag: str | None = None, app_port: str | None = None,
    registry_token: str | None = None,
    registry_user: str | None = None,
    env_vars: dict[str, str] | None = None,
) -> None:
    name = stack_name or STACK_NAME
    compose_content = read_compose_file(stack_file)
    if image_tag:
        compose_content = _substitute_image_tag(compose_content, image_tag)
    if app_port:
        compose_content = _substitute_app_port(compose_content, app_port)
    if env_vars and "GITEA_TOKEN" in env_vars:
        compose_content = _substitute_gitea_token(compose_content, env_vars["GITEA_TOKEN"])
    endpoint_id = find_endpoint_id(base_url, headers)

    image = f"{REGISTRY_URL}/homelab/homelab-base-image:{image_tag or 'latest'}"
    pull_image_on_host(base_url, headers, endpoint_id, image, registry_token, registry_user)

    stack_id = find_stack_id(base_url, headers, name)

    if stack_id is not None:
        # Workaround: Portainer's update with PullImage fails with "unauthorized: reqPackageAccess"
        # when registry auth isn't properly propagated. Delete-and-recreate always works because
        # it uses the create code path which doesn't trigger compose pull in the same way.
        print(f"Found existing stack '{name}' (ID={stack_id}) — deleting before recreate")
        delete_stack(base_url, headers, stack_id, endpoint_id, max_retries=max_retries)
        stack_id = None  # Force create path

    if stack_id is None:
        stack_id = create_stack(base_url, headers, endpoint_id, compose_content, name,
                                max_retries=max_retries, env_vars=env_vars)


def main() -> None:
    script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    default_compose = os.path.join(script_dir, "docker-compose.deploy.yml")

    parser = argparse.ArgumentParser(description="Portainer deploy helper for homelab")
    parser.add_argument(
        "--test-only",
        action="store_true",
        help="Only test credentials and connectivity, do not deploy",
    )
    parser.add_argument(
        "--stack-file",
        default=default_compose,
        help=f"Path to docker-compose file (default: {default_compose})",
    )
    parser.add_argument(
        "--stack-name",
        default="homelab-base",
        help="Stack name (default: homelab-base)",
    )
    parser.add_argument(
        "--image-tag",
        help="Image tag to substitute in compose file (e.g. feature-latest)",
    )
    parser.add_argument(
        "--app-port",
        help="Override HOMELAB_PORT in compose file (e.g. 18845 for feature stacks)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        help="HTTP 500 retry count for create, update, and restart (default: 3)",
    )
    parser.add_argument(
        "--registry-token",
        help="Token for Docker registry authentication (default: GITEA_TOKEN env)",
    )
    parser.add_argument(
        "--registry-user",
        help="Username for Docker registry authentication (default: REGISTRY_API_USER env or 'token')",
    )
    args = parser.parse_args()

    portainer_url, api_key = load_credentials()
    headers = {"X-API-Key": api_key, "Content-Type": "application/json"}
    base_url = portainer_url.rstrip("/")

    if not test_connection(base_url, headers):
        sys.exit(1)

    if args.test_only:
        print("Credential test PASSED")
        return

    registry_token = args.registry_token or os.getenv("REGISTRY_API_TOKEN") or os.getenv("GITEA_TOKEN")
    registry_user = args.registry_user or os.getenv("REGISTRY_API_USER") or "token"
    gitea_token = os.getenv("GITEA_TOKEN", "")
    env_vars = {}
    if gitea_token:
        env_vars["GITEA_TOKEN"] = gitea_token

    deploy(base_url, headers, args.stack_file,
           max_retries=args.max_retries, stack_name=args.stack_name,
           image_tag=args.image_tag, app_port=args.app_port,
           registry_token=registry_token, registry_user=registry_user,
           env_vars=env_vars)


if __name__ == "__main__":
    main()
