#!/usr/bin/env bash

# =============================================================================
# Automated test for `aimctl litellm start`
# =============================================================================
# This script reproduces the manual steps described in `TEST.md` and verifies
# that the LiteLLM gateway can be started from an arbitrary directory.
#
# It performs the following actions:
#   1. Stops any existing LiteLLM stack (to ensure a clean start).
#   2. Creates a temporary working directory outside the repository and cd's into it.
#   3. Starts the LiteLLM service using the `aimctl` binary.
#   4. Waits for the health endpoint (`/health/liveliness`) to become reachable.
#   5. Verifies that the container is healthy and that the generated config file
#      is bind‑mounted correctly.
#   6. Cleans up the stack on exit (via a trap).
#
# The script exits with status 0 on success and a non‑zero status on any failure.
# =============================================================================

set -euo pipefail

# -----------------------------------------------------------------------------
# Helper functions
# -----------------------------------------------------------------------------
log() {
    printf "[test_litellm_start] %s\n" "$*"
}

die() {
    log "ERROR: $*"
    exit 1
}

cleanup() {
    log "Stopping any running LiteLLM stack…"
    aimctl litellm stop || true
}

trap cleanup EXIT

# -----------------------------------------------------------------------------
# Step 1 – ensure a clean state
# -----------------------------------------------------------------------------
log "Ensuring no previous LiteLLM stack is running"
aimctl litellm stop || true

# -----------------------------------------------------------------------------
# Step 2 – create a temporary working directory
# -----------------------------------------------------------------------------
TMPDIR=$(mktemp -d)
log "Created temporary directory: $TMPDIR"
cd "$TMPDIR"

# -----------------------------------------------------------------------------
# Step 3 – start the LiteLLM service
# -----------------------------------------------------------------------------
log "Starting LiteLLM…"

echo "Current working directory: $(pwd)"

# Enable Docker Compose debug output for visibility (optional)
COMPOSE_DEBUG=1 aimctl litellm start

# -----------------------------------------------------------------------------
# Step 4 – wait for the health endpoint
# -----------------------------------------------------------------------------
HEALTH_URL="http://127.0.0.1:4040/health/liveliness"
curl -s "$HEALTH_URL" | grep -q "I'm alive"
if ! curl -s "$HEALTH_URL" | grep -q "I'm alive"; then
    die "Health endpoint did not become alive within timeout"
fi

# -----------------------------------------------------------------------------
# Step 5 – verify container health and bind mount
# -----------------------------------------------------------------------------
log "Checking Docker container status"
CONTAINER_ID=$(docker ps -a --filter "name=aimctl-litellm-1" --format "{{.ID}}")
if [[ -z $CONTAINER_ID ]]; then
    die "LiteLLM container not found"
fi

STATUS=$(docker inspect "$CONTAINER_ID" --format '{{.State.Health.Status}}')
if [[ $STATUS != "healthy" ]]; then
    die "Container is not healthy (status: $STATUS)"
fi

log "Verifying bind mount for generated config"
MOUNTS=$(docker inspect "$CONTAINER_ID" --format '{{json .Mounts}}' | jq -r '.[].Source')
EXPECTED="${HOME}/.config/aimctl/litellm.generated.yaml"
if [[ "$MOUNTS" != *"$EXPECTED"* ]]; then
    die "Expected bind mount $EXPECTED not present (found mounts: $MOUNTS)"
fi


