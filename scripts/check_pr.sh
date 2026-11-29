#!/bin/sh
set -euo pipefail

extract_token() {
  if [ -n "${GITEA_TOKEN:-}" ]; then
    printf '%s' "$GITEA_TOKEN"
    return
  fi
  if [ -f secrets.env ]; then
    token=$(grep "^GITEA_TOKEN" secrets.env | sed 's/.*=//; s/"//g')
    printf '%s' "$token"
  fi
}

token=$(extract_token)
if [ -z "$token" ]; then
  echo "false"
  exit 0
fi

repo="${CI_REPO:-HomeLab/homelab}"
branch="${CI_COMMIT_BRANCH:-}"
forge_url="${CI_FORGE_URL:-https://github.com/macmattes-homelab}"

if [ -z "$branch" ]; then
  echo "false"
  exit 0
fi

url="${forge_url}/api/v1/repos/${repo}/pulls?state=open&head=${repo%%/*}:${branch}"
echo "🔍 DEBUG check_pr repo=${repo} branch=${branch} url=${url}" >&2
count=$(curl -s -H "Authorization: token $token" \
  "$url" \
  | jq '. | length')
echo "🔍 DEBUG check_pr count=${count}" >&2

if [ "$count" -gt 0 ] && [ "$count" != "null" ]; then
  echo "true"
else
  echo "false"
fi
