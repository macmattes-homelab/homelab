#!/usr/bin/env bash
# setup_analysis_package.sh — Homelab Analysis Setup (venv + pip + Gitea PyPI)
# - Laeuft in jedem Ordner (kein Repo noetig)
# - Erstellt venv im ~/Software-Ordner (Standard: venv-pythonXYZ)
# - Optional: installiert Git, setzt user/email, erstellt SSH-Key
# - Schreibt .env/.env.template (nur wenn fehlend)
# - Optional: installiert Vault CLI via APT
# - Installiert homelab via SSH-Repo oder Gitea-PyPI (mit Fallback)
set -euo pipefail

C_GREEN="\033[1;32m"; C_YEL="\033[1;33m"; C_RED="\033[1;31m"; C_BLU="\033[1;34m"; C_DIM="\033[2m"; C_RST="\033[0m"
ok()   { echo -e "${C_GREEN}✅ $*${C_RST}"; }
info() { echo -e "${C_BLU}ℹ️  $*${C_RST}"; }
warn() { echo -e "${C_YEL}⚠️  $*${C_RST}"; }
err()  { echo -e "${C_RED}❌ $*${C_RST}" >&2; }
dim()  { echo -e "${C_DIM}$*${C_RST}"; }

echo ""
echo "────────────────────────────────────────────────────────────"
echo " 🔧 Homelab Analysis Setup (Package Install)"
echo "────────────────────────────────────────────────────────────"
echo ""

command -v python3 >/dev/null 2>&1 || { err "python3 nicht installiert"; exit 1; }
ok "python3 gefunden."

# =============== 1) Git (optional) ===========================
install_git() {
  if ! command -v apt-get >/dev/null 2>&1; then
    warn "apt-get nicht verfuegbar → Git bitte manuell installieren."
    return 1
  fi
  if ! command -v sudo >/dev/null 2>&1; then
    warn "sudo fehlt → Git bitte manuell installieren."
    return 1
  fi
  info "Installiere Git via APT …"
  sudo apt-get update && sudo apt-get install -y git openssh-client
}

configure_git_identity() {
  local name email
  name="$(git config --global user.name || true)"
  email="$(git config --global user.email || true)"
  if [ -z "$name" ]; then
    read -r -p "Git user.name setzen: " name
    [ -n "$name" ] && git config --global user.name "$name"
  fi
  if [ -z "$email" ]; then
    read -r -p "Git user.email setzen: " email
    [ -n "$email" ] && git config --global user.email "$email"
  fi
}

ensure_ssh_key() {
  local key_path="${HOME}/.ssh/id_ed25519"
  if [ -f "$key_path" ]; then
    ok "SSH-Key vorhanden: $key_path"
  else
    info "Erzeuge SSH-Key (ed25519) …"
    mkdir -p "${HOME}/.ssh"
    ssh-keygen -t ed25519 -f "$key_path" -C "${USER}@$(hostname)" -N ""
    ok "SSH-Key erstellt."
  fi
  echo ""
  echo "Public Key (in Gitea hinterlegen):"
  cat "${key_path}.pub"
  echo ""
  echo "SSH-Keys (GitHub): https://github.com/settings/keys"
  echo ""
  read -r -p "Druecke Enter, sobald der Key in Gitea hinterlegt ist ..." _
}

if [ "${HOMELAB_SETUP_GIT:-true}" = "true" ]; then
  if command -v git >/dev/null 2>&1; then
    ok "Git gefunden."
  else
    warn "Git nicht gefunden."
    install_git || warn "Git Installation fehlgeschlagen. Bitte manuell installieren."
  fi
  if command -v git >/dev/null 2>&1; then
    configure_git_identity
  fi
  if command -v ssh-keygen >/dev/null 2>&1; then
    ensure_ssh_key
  else
    warn "ssh-keygen fehlt → SSH-Key nicht erstellt."
  fi
else
  dim "Optional: HOMELAB_SETUP_GIT=false setzen, um Git/SSH-Key zu ueberspringen."
fi

# =============== 2) Vault CLI (optional) =====================
install_vault_cli() {
  if ! command -v apt-get >/dev/null 2>&1; then
    warn "apt-get nicht verfuegbar → Vault CLI bitte manuell installieren."
    return 1
  fi
  if ! command -v sudo >/dev/null 2>&1; then
    warn "sudo fehlt → Vault CLI bitte manuell installieren."
    return 1
  fi

  CODENAME=""
  if [ -f /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    CODENAME="${VERSION_CODENAME:-}"
  fi
  [ -z "$CODENAME" ] && CODENAME="noble"

  info "Installiere Vault CLI via APT (Codename: $CODENAME) …"
  curl -fsSL https://apt.releases.hashicorp.com/gpg | sudo gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
  echo "deb [signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $CODENAME main" \
    | sudo tee /etc/apt/sources.list.d/hashicorp.list >/dev/null
  sudo apt-get update && sudo apt-get install -y vault
}

vault_on_host() {
  command -v flatpak-spawn >/dev/null 2>&1 || return 1
  flatpak-spawn --host test -x /usr/bin/vault >/dev/null 2>&1
}

maybe_write_vault_cli_cmd() {
  local env_file=".env"
  local key="HOMELAB_VAULT_CLI_CMD"
  local value="flatpak-spawn --host /usr/bin/vault"

  [ -f "$env_file" ] || return 0
  grep -q "^${key}=" "$env_file" && return 0
  echo "${key}=${value}" >> "$env_file"
  ok "In .env gesetzt: ${key}"
}

if command -v vault >/dev/null 2>&1; then
  ok "Vault CLI gefunden."
elif vault_on_host; then
  ok "Vault CLI auf Host gefunden (Flatpak)."
  dim "Nutze bei Bedarf: HOMELAB_VAULT_CLI_CMD='flatpak-spawn --host /usr/bin/vault'"
  maybe_write_vault_cli_cmd
else
  warn "Vault CLI nicht gefunden."
  if [ "${HOMELAB_INSTALL_VAULT_CLI:-true}" = "true" ]; then
    install_vault_cli || warn "Vault CLI Installation fehlgeschlagen. Bitte manuell installieren."
  else
    dim "Optional: HOMELAB_INSTALL_VAULT_CLI=false setzen, um Vault CLI Installation zu ueberspringen."
  fi
fi

# =============== 3) .env/.env.template =======================
if [ ! -f ".env.template" ]; then
  info "Schreibe .env.template …"
  cat > .env.template <<'EOF'
#######################################################################
# 🧠 HOMELAB – ENVIRONMENT TEMPLATE
#
# Seit der Vault-Integration werden nahezu alle Secrets und
# Konfigurationswerte zentral aus HashiCorp Vault geladen.
# Diese Datei enthält nur noch die Bootstrap-Variablen, die
# für die Vault-Anbindung und den Deployment-Kontext nötig sind.
#
# Alle anderen Werte (MinIO, InfluxDB, Portainer, Seafile, etc.)
# werden automatisch aus Vault bezogen, sobald HOMELAB_VAULT_ENABLED
# und HOMELAB_VAULT_TOKEN gesetzt sind.
#
# So nutzt du Vault:
#   1. HOMELAB_VAULT_ENDPOINT auf deinen Vault-Server setzen
#   2. HOMELAB_VAULT_TOKEN setzen oder `homelab vault-init` ausführen
#   3. HOMELAB_VAULT_ENABLED=true (Default)
#   4. Fertig – alle Secrets werden automatisch aus Vault geladen
#######################################################################


##########################################
# 🔐 VAULT-BOOTSTRAP
##########################################
# Endpunkt des Vault-Servers (z. B. https://vault.example.com)
#HOMELAB_VAULT_ENDPOINT=https://vault.example.com

# Vault-Token (wird nach `vault-init` automatisch gespeichert)
#HOMELAB_VAULT_TOKEN=

# Vault aktivieren/deaktivieren (Default: true)
#HOMELAB_VAULT_ENABLED=true

# Standard-Secret-Pfad für ENV-Fallbacks
#HOMELAB_VAULT_SECRET_PATH=secret/data/homelab/dev


##########################################
# 🏗️  DEPLOYMENT-KONTEXT
##########################################
# Umgebung (z. B. analysis, dev, prod)
#HOMELAB_ENV=dev

# Port des Frontend-Containers (für lokalen Deploy)
#HOMELAB_FRONTEND_PORT=8844
EOF
  ok ".env.template erstellt."
else
  info ".env.template existiert – unveraendert."
fi

if [ ! -f ".env" ]; then
  info "Erzeuge .env aus .env.template …"
  cp .env.template .env
  ok ".env erstellt."
else
  info ".env existiert – unveraendert."
fi

# =============== 4) venv + pip ===============================
ROOT_DIR="${HOMELAB_SOFTWARE_DIR:-${HOME}/Software}"
mkdir -p "$ROOT_DIR"

PY_MM="$(python3 -c 'import sys; print(f"{sys.version_info.major}{sys.version_info.minor}")')"
VENV_DIR_DEFAULT="${ROOT_DIR}/venv-python${PY_MM}"
VENV_DIR="${HOMELAB_VENV_DIR:-$VENV_DIR_DEFAULT}"
if [ ! -d "$VENV_DIR" ]; then
  info "Erzeuge venv in ${VENV_DIR} …"
  python3 -m venv "$VENV_DIR"
else
  info "venv existiert bereits: ${VENV_DIR}"
fi

# shellcheck disable=SC1090
. "${VENV_DIR}/bin/activate"
ok "venv aktiv."

info "Upgrade pip …"
python -m pip install --upgrade pip
python -m pip install "wheel<0.46.0"

info "Installiere Poetry in venv …"
python -m pip install poetry
ok "Poetry installiert."

configure_poetry_for_active_venv() {
  if [ ! -f "pyproject.toml" ]; then
    dim "Kein pyproject.toml gefunden → Poetry-Konfig wird uebersprungen."
    return 0
  fi

  export POETRY_VIRTUALENVS_CREATE=false
  export POETRY_VIRTUALENVS_PREFER_ACTIVE_PYTHON=true

  poetry config virtualenvs.create false --local
  if poetry config --list | grep -q "^virtualenvs\.prefer-active-python"; then
    poetry config virtualenvs.prefer-active-python true --local
  else
    dim "Poetry-Option virtualenvs.prefer-active-python nicht verfuegbar → ueberspringe."
  fi
  ok "Poetry nutzt die aktive venv (lokale Config gesetzt)."
}

configure_poetry_for_active_venv

# =============== 5) VSCode Settings (optional) ===============
info "Schreibe VSCode settings.json …"
VENV_PY="${VENV_DIR}/bin/python"
VENV_PY="$VENV_PY" python - <<'PY'
import json
import os
from pathlib import Path

settings_path = Path(".vscode/settings.json")
settings_path.parent.mkdir(parents=True, exist_ok=True)

data = {}
if settings_path.exists():
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        data = {}

def ensure_key(path, value):
    cur = data
    for key in path[:-1]:
        if key not in cur or not isinstance(cur[key], dict):
            cur[key] = {}
        cur = cur[key]
    if path[-1] not in cur:
        cur[path[-1]] = value

venv_path = Path(os.environ.get("VENV_PY", ""))
ensure_key(["terminal.integrated.defaultProfile.linux"], "bash")
ensure_key(["terminal.integrated.profiles.linux"], {})

profiles = data.get("terminal.integrated.profiles.linux")
if isinstance(profiles, dict):
    bash_profile = profiles.get("bash")
    if not isinstance(bash_profile, dict):
        bash_profile = {}
        profiles["bash"] = bash_profile
    bash_profile.setdefault("path", "/bin/bash")
    bash_profile.setdefault("args", ["-l"])

if venv_path.as_posix():
    ensure_key(["python.defaultInterpreterPath"], venv_path.as_posix())
ensure_key(["python.terminal.activateEnvironment"], True)

settings_path.write_text(
    json.dumps(data, indent=2, ensure_ascii=True) + "\n",
    encoding="utf-8",
)
PY
ok "VSCode settings.json geschrieben."

PYPI_BASE_URL="${HOMELAB_PYPI_URL:-https://github.com/macmattes-homelab/homelab/releases}"
if [[ "$PYPI_BASE_URL" == */simple ]]; then
  PYPI_SIMPLE_URL="$PYPI_BASE_URL"
else
  PYPI_SIMPLE_URL="${PYPI_BASE_URL%/}/simple"
fi

PYPI_USER="${HOMELAB_PYPI_USER:-${GITEA_USERNAME:-}}"
PYPI_TOKEN="${HOMELAB_PYPI_TOKEN:-${GITEA_PYPI_TOKEN:-${GITEA_TOKEN:-}}}"
HAVE_PYPI_CREDS="false"
if [ -n "$PYPI_USER" ] && [ -n "$PYPI_TOKEN" ]; then
  HAVE_PYPI_CREDS="true"
fi

PIP_INDEX_URL="$PYPI_SIMPLE_URL"
if [ "$HAVE_PYPI_CREDS" = "true" ]; then
  if [[ "$PYPI_SIMPLE_URL" == https://* ]]; then
    PIP_INDEX_URL="https://${PYPI_USER}:${PYPI_TOKEN}@${PYPI_SIMPLE_URL#https://}"
  elif [[ "$PYPI_SIMPLE_URL" == http://* ]]; then
    PIP_INDEX_URL="http://${PYPI_USER}:${PYPI_TOKEN}@${PYPI_SIMPLE_URL#http://}"
  fi
else
  warn "Kein eigener Paketindex gesetzt (HOMELAB_PYPI_URL) - Installation erfolgt aus dem Git-Repo."
  PIP_INDEX_URL="https://pypi.org/simple"
fi

if [ "${HOMELAB_WRITE_PIP_CONF:-true}" = "true" ]; then
  PIP_CONF_PATH="${VENV_DIR}/pip.conf"
  cat > "$PIP_CONF_PATH" <<EOF
[global]
index-url = ${PIP_INDEX_URL}
extra-index-url = https://pypi.org/simple
EOF
  ok "pip-Config geschrieben: ${PIP_CONF_PATH}"
else
  dim "Optional: HOMELAB_WRITE_PIP_CONF=true, um pip-Config im venv zu schreiben."
fi

HOMELAB_PACKAGE_SPEC="${HOMELAB_PACKAGE_SPEC:-homelab}"
if [ -n "${HOMELAB_VERSION:-}" ]; then
  HOMELAB_PACKAGE_SPEC="homelab==${HOMELAB_VERSION}"
fi

SSH_REPO_DEFAULT="git+https://github.com/macmattes-homelab/homelab.git@main"
SSH_REPO="${HOMELAB_SSH_REPO:-$SSH_REPO_DEFAULT}"
INSTALL_METHOD="${HOMELAB_INSTALL_METHOD:-auto}"

install_from_pypi() {
  info "Installiere ${HOMELAB_PACKAGE_SPEC} aus dem Paketindex …"
  python -m pip install --no-input \
    --index-url "$PIP_INDEX_URL" \
    --extra-index-url "https://pypi.org/simple" \
    "$HOMELAB_PACKAGE_SPEC"
}

install_from_ssh() {
  if ! command -v git >/dev/null 2>&1; then
    warn "git nicht gefunden → Git-Install nicht moeglich."
    return 1
  fi
  if ! command -v ssh >/dev/null 2>&1; then
    warn "ssh nicht gefunden → Git-Install nicht moeglich."
    return 1
  fi
  info "Installiere homelab aus dem Git-Repo …"
  GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new}" \
    python -m pip install --no-input "$SSH_REPO"
}

if [ "$INSTALL_METHOD" = "ssh" ]; then
  install_from_ssh || { err "Git-Install fehlgeschlagen."; exit 1; }
elif [ "$INSTALL_METHOD" = "pypi" ]; then
  install_from_pypi
else
  if install_from_ssh; then
    ok "Git-Install erfolgreich."
  else
    warn "Git-Install fehlgeschlagen → fallback auf Paketindex."
    install_from_pypi
  fi
fi

python - <<'PY'
import homelab
print("homelab OK:", homelab.__file__)
PY

info "Installiere pytest in venv (Baseline-Dev-Tool) …"
python -m pip install pytest
ok "pytest installiert."

ok "Homelab installiert."
echo ""
dim "Hinweis: Setze HOMELAB_VAULT_ENDPOINT/HOMELAB_VAULT_TOKEN/HOMELAB_VAULT_SECRET_PATH, falls Vault genutzt wird."
echo ""
