import os
import shlex
import shutil
import subprocess
from pathlib import Path

import requests

from homelab.connect.config.constants import DEFAULT_VAULT_ENDPOINT

# ~/.vault-token with fallback for constrained environments
try:
    _home = Path.home()
except (RuntimeError, OSError):
    _home = Path(os.getenv("HOME") or os.getenv("USERPROFILE") or ".")
TOKEN_PATH = _home / ".vault-token"


def vault_available() -> bool:
    if os.getenv("HOMELAB_VAULT_CLI_CMD"):
        return True
    cli_path = os.getenv("HOMELAB_VAULT_CLI_PATH")
    if cli_path and Path(cli_path).exists():
        return True
    return shutil.which("vault") is not None


def _read_token_file() -> str | None:
    try:
        if TOKEN_PATH.exists():
            token = TOKEN_PATH.read_text().strip()
            return token or None
    except OSError:
        return None
    return None


def get_token() -> str | None:
    token = os.getenv("HOMELAB_VAULT_TOKEN")
    if token:
        return token
    return _read_token_file()


def login_cli() -> None:
    if not vault_available():
        raise RuntimeError("vault CLI nicht gefunden")

    cmd = None
    cli_cmd = os.getenv("HOMELAB_VAULT_CLI_CMD")
    if cli_cmd:
        cmd = shlex.split(cli_cmd)
    else:
        cli_path = os.getenv("HOMELAB_VAULT_CLI_PATH")
        cmd = [cli_path] if cli_path else ["vault"]
    vault_args = ["login", "-method=oidc"]
    oidc_role = os.getenv("HOMELAB_VAULT_OIDC_ROLE")
    if oidc_role:
        vault_args.append(f"role={oidc_role}")
    auth_mount = os.getenv("HOMELAB_VAULT_OIDC_AUTH_MOUNT")
    if auth_mount:
        vault_args.append(f"-path={auth_mount}")

    env = os.environ.copy()
    env["VAULT_ADDR"] = (
        os.getenv("HOMELAB_VAULT_ADDR")
        or os.getenv("HOMELAB_VAULT_ENDPOINT")
        or DEFAULT_VAULT_ENDPOINT
    )

    if cmd and cmd[0].endswith("flatpak-spawn"):
        if "env" not in cmd and not any(part.startswith("VAULT_ADDR=") for part in cmd):
            env_parts = ["env", f"VAULT_ADDR={env.get('VAULT_ADDR')}"]
            vault_idx = None
            if cmd[-1].endswith("vault"):
                vault_idx = len(cmd) - 1
            else:
                try:
                    vault_idx = cmd.index("vault")
                except ValueError:
                    vault_idx = None
            if vault_idx is None:
                cmd = cmd + env_parts + vault_args
            else:
                cmd = cmd[:vault_idx] + env_parts + cmd[vault_idx:] + vault_args
    else:
        cmd += vault_args

    subprocess.run(cmd, check=True, env=env, timeout=10)  # Kommando ist Liste ohne shell, Quelle: kontrollierte ENV/CLI-Pfade


def clear_token() -> None:
    if os.getenv("HOMELAB_VAULT_TOKEN_KEEP", "").lower() in ("1", "true", "yes"):
        return
    try:
        if TOKEN_PATH.exists():
            TOKEN_PATH.unlink()
    except OSError:  # Best-Effort-Löschung der Token-Datei
        pass


def login_approle(
    role_id: str | None = None,
    secret_id: str | None = None,
    mount_path: str = "approle",
    addr: str | None = None,
) -> str | None:
    """
    Authentifizieren via AppRole und gibt einen Client-Token zurück.

    Liest Credentials aus Parametern oder ENV:
      - HOMELAB_VAULT_APPROLE_ROLE_ID
      - HOMELAB_VAULT_APPROLE_SECRET_ID
      - HOMELAB_VAULT_APPROLE_MOUNT_PATH (optional, default: approle)
    """
    role_id = role_id or os.getenv("HOMELAB_VAULT_APPROLE_ROLE_ID")
    secret_id = secret_id or os.getenv("HOMELAB_VAULT_APPROLE_SECRET_ID")
    mount_path = (
        os.getenv("HOMELAB_VAULT_APPROLE_MOUNT_PATH", mount_path)
        or mount_path
    )

    if not role_id or not secret_id:
        return None

    vault_addr = (
        addr
        or os.getenv("HOMELAB_VAULT_ADDR")
        or os.getenv("HOMELAB_VAULT_ENDPOINT")
        or DEFAULT_VAULT_ENDPOINT
    )
    try:
        resp = requests.post(
            f"{vault_addr}/v1/auth/{mount_path}/login",
            json={"role_id": role_id, "secret_id": secret_id},
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        auth_data = resp.json().get("auth", {})
        return auth_data.get("client_token")
    except requests.RequestException:
        return None


def ensure_login(
    allow_approle: bool = True,
) -> str | None:
    token = get_token()
    if token:
        return token

    if os.getenv("CI", "").lower() in ("1", "true", "yes"):
        return None

    if allow_approle:
        approle_token = login_approle()
        if approle_token:
            return approle_token

    try:
        login_cli()
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return None

    return get_token()


def _is_token_valid(token: str) -> bool:
    """
    Prüft, ob ein Vault-Token noch gültig ist.
    """
    try:
        vault_addr = os.getenv("HOMELAB_VAULT_ENDPOINT", DEFAULT_VAULT_ENDPOINT)
        resp = requests.get(
            f"{vault_addr}/v1/auth/token/lookup-self",
            headers={"X-Vault-Token": token},
            timeout=3,
        )
        return resp.status_code == 200
    except requests.RequestException:
        return False
