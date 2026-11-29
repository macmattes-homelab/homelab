#!/usr/bin/env bash
set -euo pipefail

PROTECTED_BRANCHES="main master develop"
STALE_DAYS=14
DRY_RUN=true

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) DRY_RUN=false ;;
    --stale-days) STALE_DAYS="$2"; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
  shift
done

REMOTE="${CI_REMOTE:-origin}"

if ! command -v git >/dev/null 2>&1; then
  echo "git not found" >&2
  exit 1
fi

git fetch --prune "$REMOTE" 2>&1 || echo "Warning: fetch failed, continuing with local refs" >&2

STALE_BRANCHES=()
while IFS= read -r branch; do
  branch="${branch#"$REMOTE"/}"

  # Remote-HEAD-Symref (z. B. "HEAD -> main") ist kein Branch
  case "$branch" in
    ""|HEAD|*" -> "*) continue ;;
  esac

  skip=false
  for protected in $PROTECTED_BRANCHES; do
    if [ "$branch" = "$protected" ]; then
      skip=true
      break
    fi
  done
  $skip && continue

  last_commit=$(git log -1 --format="%ct" "$REMOTE/$branch" 2>/dev/null || echo "0")
  now=$(date +%s)
  age_days=$(( (now - last_commit) / 86400 ))

  if [ "$age_days" -ge "$STALE_DAYS" ]; then
    STALE_BRANCHES+=("$branch")
  fi
done < <(git branch -r --list "$REMOTE/*" 2>/dev/null | sed 's/^[[:space:]]*//' | grep -v -- ' -> ' || true)

if [ ${#STALE_BRANCHES[@]} -eq 0 ]; then
  echo "No stale branches found (older than ${STALE_DAYS} days)."
  exit 0
fi

echo "Found ${#STALE_BRANCHES[@]} stale branch(es) (older than ${STALE_DAYS} days):"
printf '  - %s\n' "${STALE_BRANCHES[@]}"

if [ "$DRY_RUN" = true ]; then
  echo
  echo "Dry-run mode. Run with --apply to delete."
  exit 0
fi

echo
echo "Deleting stale branches..."

deleted=0
failed=0
for branch in "${STALE_BRANCHES[@]}"; do
  if git push "$REMOTE" --delete "$branch" 2>/dev/null; then
    echo "  ✓ Deleted $branch"
    deleted=$((deleted + 1))
  else
    echo "  ✗ Failed to delete $branch" >&2
    failed=$((failed + 1))
  fi
done

echo
echo "Done: $deleted deleted, $failed failed."
[ "$failed" -gt 0 ] && exit 1 || exit 0
