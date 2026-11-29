#!/usr/bin/env bash
# scripts/vault-write-ssh-secrets.sh
#
# Schreibt SSH-Secrets in Vault KVv2.
# Erwartet: VAULT_ADDR, VAULT_TOKEN, SSH_USERNAME, SSH_PASSWORD, SSH_HOST
# Setzt VAULT_SSH_PATH in secret/data/homelab/dev und SSH-Credentials in secret/data/homelab/ssh.
set -euo pipefail

VAULT_ADDR="${VAULT_ADDR:-}"
VAULT_TOKEN="${VAULT_TOKEN:-}"
SSH_USERNAME="${SSH_USERNAME:-}"
SSH_PASSWORD="${SSH_PASSWORD:-}"
SSH_HOST="${SSH_HOST:-}"
VAULT_SSH_PATH="secret/data/homelab/ssh"
VAULT_DEV_PATH="secret/data/homelab/dev"

err() {
  echo "[ERROR] $*" >&2
}

if [ -z "$VAULT_ADDR" ]; then err "VAULT_ADDR not set"; exit 1; fi
if [ -z "$VAULT_TOKEN" ]; then err "VAULT_TOKEN not set"; exit 1; fi

if ! command -v curl >/dev/null 2>&1; then
  err "curl is required but not found"
  exit 1
fi

vault_write() {
  local path="$1"
  local data="$2"
  local url="${VAULT_ADDR}/v1/${path}"
  local http_code
  local response

  response=$(curl -s -w "%{http_code}" -o /tmp/vault_response.json \
    --request POST \
    --header "X-Vault-Token: ${VAULT_TOKEN}" \
    --header "Content-Type: application/json" \
    --data "${data}" \
    "${url}" 2>&1)
  http_code="${response: -3}"

  if [ "${http_code}" -ne 200 ] && [ "${http_code}" -ne 204 ]; then
    local body
    body=$(cat /tmp/vault_response.json 2>/dev/null || echo "no body")
    err "Vault write to ${path} failed (HTTP ${http_code}): ${body}"
    return 1
  fi

  echo "[OK] Vault write to ${path} successful (HTTP ${http_code})"
  rm -f /tmp/vault_response.json
}

echo "=== vault-write-ssh-secrets.sh ==="
echo "VAULT_ADDR=${VAULT_ADDR}"

# Schritt 1: VAULT_SSH_PATH in dev path setzen
echo "--- Step 1: Setting VAULT_SSH_PATH in ${VAULT_DEV_PATH} ---"
dev_data=$(jq -n --arg path "${VAULT_SSH_PATH}" '{data: {VAULT_SSH_PATH: $path}}' 2>/dev/null || echo '{"data":{"VAULT_SSH_PATH":"secret/data/homelab/ssh"}}')
vault_write "${VAULT_DEV_PATH}" "${dev_data}"

# Schritt 2: SSH-Credentials schreiben
echo "--- Step 2: Writing SSH credentials to ${VAULT_SSH_PATH} ---"
if [ -z "$SSH_USERNAME" ]; then err "SSH_USERNAME not set"; exit 1; fi
if [ -z "$SSH_PASSWORD" ]; then err "SSH_PASSWORD not set"; exit 1; fi
if [ -z "$SSH_HOST" ]; then err "SSH_HOST not set"; exit 1; fi

ssh_data=$(jq -n \
  --arg user "${SSH_USERNAME}" \
  --arg pass "${SSH_PASSWORD}" \
  --arg host "${SSH_HOST}" \
  '{data: {SSH_USERNAME: $user, SSH_PASSWORD: $pass, SSH_HOST: $host}}' \
  2>/dev/null || echo "{\"data\":{\"SSH_USERNAME\":\"${SSH_USERNAME}\",\"SSH_PASSWORD\":\"${SSH_PASSWORD}\",\"SSH_HOST\":\"${SSH_HOST}\"}}")

vault_write "${VAULT_SSH_PATH}" "${ssh_data}"

echo "=== Done ==="
