#!/usr/bin/env bash
# Woodpecker Agent Bootstrap Script
# ====================================
# Run this on the management host to create or restart
# Woodpecker agent containers that connect to the central server.
#
# Usage:
#   # Create/restart a specific agent
#   ./woodpecker_agent_bootstrap.sh --agent-id 21
#
#   # Create standby agents to reach target capacity
#   ./woodpecker_agent_bootstrap.sh --ensure-capacity 6 --agent-token-file /path/to/token
#
#   # List current woodpecker containers
#   ./woodpecker_agent_bootstrap.sh --list
#
# Requires:
#   - Docker (local socket /var/run/docker.sock)
#   - curl + jq (for API calls, or pass --agent-token directly)
#   - WOODPECKER_TOKEN env var (for API discovery) OR --agent-token

set -euo pipefail

WOODPECKER_SERVER="${WOODPECKER_SERVER:-woodpecker.example.com:9000}"
WOODPECKER_API="${WOODPECKER_API:-https://woodpecker.example.com}"
WOODPECKER_AGENT_IMAGE="${WOODPECKER_AGENT_IMAGE:-woodpeckerci/woodpecker-agent:v4.0.0}"
AGENT_CAPACITY="${AGENT_CAPACITY:-7}"
REPO_LIMIT="${REPO_LIMIT:-1}"
GRPC_SECURE="${GRPC_SECURE:-true}"

# Allowlist of permitted agent images (glob patterns supported)
ALLOWED_AGENT_IMAGES=(
    "woodpeckerci/woodpecker-agent:v4.*"
    "woodpeckerci/woodpecker-agent:v3.*"
    "docker.io/woodpeckerci/woodpecker-agent:v4.*"
    "docker.io/woodpeckerci/woodpecker-agent:v3.*"
    "ghcr.io/macmattes-homelab/*"
)

_validate_agent_image() {
    local image="$1"
    for pattern in "${ALLOWED_AGENT_IMAGES[@]}"; do
        local regex
        regex=$(echo "$pattern" | sed 's/[.]/\\./g; s/[*]/.*/g')
        if echo "$image" | grep -qE "^${regex}$"; then
            return 0
        fi
    done
    echo "ERROR: Image '$image' is not in the allowlist. Permitted patterns:" >&2
    for p in "${ALLOWED_AGENT_IMAGES[@]}"; do
        echo "  - $p" >&2
    done
    return 1
}

usage() {
    cat <<HELP
Usage: $0 [options]

Options:
  --agent-id ID         Create/restart agent with given ID
  --agent-token TOKEN   Agent token (if not fetching via API)
  --agent-token-file F  File containing the agent token
  --agent-token-only    Only fetch/print token for --agent-id, do not create container
  --ensure-capacity N   Ensure total agent capacity >= N
  --list                List woodpecker containers on this host
  --help                Show this help

Environment:
  AGENT_CAPACITY        Max workflows per agent (default: 7)
  REPO_LIMIT            Max workflows per repository (default: 1)
  WOODPECKER_SERVER     gRPC server address
  WOODPECKER_API        REST API base URL

If --agent-id is given without --agent-token, the script will use the
WOODPECKER_TOKEN env var to fetch/generate a token from the Woodpecker API.
HELP
    exit 0
}

list_containers() {
    echo "=== Woodpecker containers on $(hostname) ==="
    docker ps -a --filter "name=woodpecker" --format "table {{.ID}}\t{{.Names}}\t{{.Status}}\t{{.Ports}}"
    echo ""
    echo "=== Running containers ==="
    docker ps --filter "name=woodpecker" --format "table {{.Names}}\t{{.Image}}\t{{.Status}}"
}

get_agent_token_from_api() {
    local aid="$1"
    local tok="${WOODPECKER_TOKEN:-}"
    if [ -z "$tok" ]; then
        echo "ERROR: WOODPECKER_TOKEN not set and no --agent-token provided" >&2
        return 1
    fi

    # First check if agent exists
    local agent_info
    agent_info=$(curl -s -f --connect-timeout 5 \
        -H "Authorization: Bearer $tok" \
        "$WOODPECKER_API/api/agents/$aid" 2>/dev/null || echo "")

    if [ -z "$agent_info" ] || echo "$agent_info" | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(1 if d.get('id') else 0)" 2>/dev/null; then
        # Agent doesn't exist — create it
        echo "Creating new agent with id=$aid..."
        local create_result
        create_result=$(curl -s -f --connect-timeout 5 \
            -X POST \
            -H "Authorization: Bearer $tok" \
            -H "Content-Type: application/json" \
            -d "{\"name\":\"agent-$aid\",\"capacity\":$AGENT_CAPACITY,\"backend\":\"docker\",\"platform\":\"linux/amd64\"}" \
            "$WOODPECKER_API/api/agents" 2>/dev/null || echo "")
        if [ -z "$create_result" ]; then
            echo "ERROR: Failed to create agent" >&2
            return 1
        fi
        echo "$create_result" | python3 -c "import json,sys; print(json.load(sys.stdin).get('token',''))"
        return 0
    fi

    # Agent exists — check if it has a token
    local existing_token
    existing_token=$(echo "$agent_info" | python3 -c "import json,sys; print(json.load(sys.stdin).get('token',''))" 2>/dev/null)
    if [ -n "$existing_token" ]; then
        echo "$existing_token"
        return 0
    fi

    # No token — generate one
    echo "Generating new token for agent $aid..."
    local token_result
    token_result=$(curl -s -f --connect-timeout 5 \
        -X POST \
        -H "Authorization: Bearer $tok" \
        "$WOODPECKER_API/api/agents/$aid/token" 2>/dev/null || echo "")
    if [ -z "$token_result" ]; then
        echo "ERROR: Failed to generate token" >&2
        return 1
    fi
    echo "$token_result" | python3 -c "import json,sys; print(json.load(sys.stdin).get('token',''))"
    return 0
}

create_or_restart_agent() {
    local aid="$1"
    local token="$2"
    local container_name="woodpecker-agent-${aid}"

    echo "=== Processing agent $aid (container: $container_name) ==="

    # Check existing container
    local container_status
    container_status=$(docker inspect "$container_name" --format "{{.State.Status}}" 2>/dev/null || echo "")

    if [ -n "$container_status" ]; then
        echo "Container exists: status=$container_status"
        if [ "$container_status" = "running" ]; then
            echo "Already running — restarting to ensure fresh token"
            docker stop "$container_name" 2>/dev/null || true
            docker rm "$container_name" 2>/dev/null || true
        elif [ "$container_status" = "exited" ]; then
            echo "Container exited — removing and recreating"
            docker rm "$container_name" 2>/dev/null || true
        else
            echo "Unexpected state '$container_status' — removing"
            docker rm -f "$container_name" 2>/dev/null || true
        fi
    fi

    # Validate image against allowlist before creating container
    if ! _validate_agent_image "$WOODPECKER_AGENT_IMAGE"; then
        return 1
    fi

    echo "Creating container $container_name..."
    docker run -d \
        --name "$container_name" \
        --restart always \
        -e "WOODPECKER_SERVER=$WOODPECKER_SERVER" \
        -e "WOODPECKER_AGENT_SECRET=$token" \
        -e "WOODPECKER_MAX_WORKFLOWS=$AGENT_CAPACITY" \
        -e "WOODPECKER_REPO_LIMIT=$REPO_LIMIT" \
        -e "WOODPECKER_GRPC_SECURE=$GRPC_SECURE" \
        -e "WOODPECKER_KEEPALIVE_TIME=5m" \
        -e "WOODPECKER_KEEPALIVE_TIMEOUT=30s" \
        -v /etc/woodpecker \
        -v /var/run/docker.sock:/var/run/docker.sock \
        "$WOODPECKER_AGENT_IMAGE"

    echo "Container started. Waiting for registration..."
    sleep 3

    # Verify
    local new_status
    new_status=$(docker ps --filter "name=$container_name" --format "{{.Status}}" 2>/dev/null || echo "")
    if [ -n "$new_status" ]; then
        echo "SUCCESS: $container_name is running ($new_status)"
    else
        echo "WARNING: Container not running. Logs:"
        docker logs "$container_name" 2>/dev/null | tail -10 || true
    fi
}

ensure_capacity() {
    local min_cap="$1"
    local token="$2"

    local tok="${WOODPECKER_TOKEN:-}"
    if [ -z "$tok" ]; then
        echo "ERROR: WOODPECKER_TOKEN required for capacity check" >&2
        return 1
    fi

    # Get current agents and their capacity
    local agents_json
    agents_json=$(curl -s -f --connect-timeout 5 \
        -H "Authorization: Bearer $tok" \
        "$WOODPECKER_API/api/agents" 2>/dev/null || echo "[]")

    local now
    now=$(date +%s)
    local alive_cap=0
    local alive_count=0
    local next_id=25  # Start from next available ID

    while IFS= read -r line; do
        local id cap lc
        id=$(echo "$line" | cut -d'|' -f1)
        cap=$(echo "$line" | cut -d'|' -f2)
        lc=$(echo "$line" | cut -d'|' -f3)
        if [ -n "$lc" ] && [ "$lc" -gt 0 ] && [ $((now - lc)) -lt 600 ]; then
            alive_cap=$((alive_cap + cap))
            alive_count=$((alive_count + 1))
        fi
    done < <(echo "$agents_json" | python3 -c "
import json, sys
data = json.load(sys.stdin)
for a in data:
    print(f'{a.get(\"id\",0)}|{a.get(\"capacity\",0)}|{a.get(\"last_contact\",0)}')
" 2>/dev/null)

    echo "Current alive: $alive_count agent(s), capacity=$alive_cap"
    echo "Target minimum: $min_cap"

    if [ "$alive_cap" -ge "$min_cap" ]; then
        echo "Capacity target already met."
        return 0
    fi

    local needed=$((min_cap - alive_cap))
    local extra_agents=$(( (needed + AGENT_CAPACITY - 1) / AGENT_CAPACITY ))
    echo "Need $needed more capacity ($extra_agents additional agent(s))"

    for i in $(seq 1 $extra_agents); do
        local new_id=$((next_id + i - 1))
        echo "Creating standby agent $new_id..."
        local new_token
        new_token=$(get_agent_token_from_api "$new_id" || echo "")
        if [ -n "$new_token" ]; then
            create_or_restart_agent "$new_id" "$new_token"
        else
            echo "ERROR: Failed to get token for agent $new_id" >&2
        fi
    done
}

# --- Main ---

ACTION=""
AGENT_ID=""
AGENT_TOKEN=""
ENSURE_CAP=""
TOKEN_FILE=""
TOKEN_ONLY=""

while [ $# -gt 0 ]; do
    case "$1" in
        --agent-id)
            if [ -z "$2" ]; then
                echo "ERROR: --agent-id requires a non-empty value" >&2
                exit 1
            fi
            AGENT_ID="$2"; shift 2 ;;
        --agent-token) AGENT_TOKEN="$2"; shift 2 ;;
        --agent-token-file) TOKEN_FILE="$2"; shift 2 ;;
        --ensure-capacity) ENSURE_CAP="$2"; shift 2 ;;
        --agent-token-only) TOKEN_ONLY="1"; shift ;;
        --list) ACTION="list"; shift ;;
        --help) usage ;;
        *) echo "Unknown option: $1"; usage ;;
    esac
done

# Read token from file if specified
if [ -n "$TOKEN_FILE" ] && [ -f "$TOKEN_FILE" ]; then
    AGENT_TOKEN=$(cat "$TOKEN_FILE" | tr -d '[:space:]')
fi

if [ "$ACTION" = "list" ]; then
    list_containers
    exit 0
fi

if [ -n "$ENSURE_CAP" ]; then
    ensure_capacity "$ENSURE_CAP" "$AGENT_TOKEN"
    exit $?
fi

if [ -n "$AGENT_ID" ]; then
    # Get token if not provided
    if [ -z "$AGENT_TOKEN" ]; then
        AGENT_TOKEN=$(get_agent_token_from_api "$AGENT_ID")
        if [ -z "$AGENT_TOKEN" ]; then
            echo "ERROR: Failed to obtain token for agent $AGENT_ID" >&2
            exit 1
        fi
    fi
    if [ -n "$TOKEN_ONLY" ]; then
        echo "$AGENT_TOKEN"
        exit 0
    fi
    create_or_restart_agent "$AGENT_ID" "$AGENT_TOKEN"
    exit $?
fi

echo "No action specified. Use --agent-id, --ensure-capacity, or --list"
usage
