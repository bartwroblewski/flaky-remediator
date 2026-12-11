#!/usr/bin/env bash
set -euo pipefail

REGISTRY="${REGISTRY:-ghcr.io}"
SOURCE_IMAGE="${SOURCE_IMAGE:-flaky-remediator-agent}"
IMAGE_NAME="${IMAGE_NAME:-flaky-remediator-agent}"
TAG="${1:-${IMAGE_TAG:-latest}}"

if ! command -v docker >/dev/null 2>&1; then
  echo "docker is required." >&2
  exit 1
fi

if ! docker image inspect "$SOURCE_IMAGE" >/dev/null 2>&1; then
  echo "Image '$SOURCE_IMAGE' was not found locally. Build it first." >&2
  exit 1
fi

OWNER="${GITHUB_USERNAME:-${GHCR_USERNAME:-}}"
if [[ -z "$OWNER" ]] && command -v gh >/dev/null 2>&1; then
  OWNER="$(gh api user --jq .login 2>/dev/null || true)"
fi
if [[ -z "$OWNER" ]]; then
  echo "Set GITHUB_USERNAME or GHCR_USERNAME, or authenticate with gh." >&2
  exit 1
fi

OWNER="$(printf '%s' "$OWNER" | tr '[:upper:]' '[:lower:]')"
TARGET_IMAGE="${REGISTRY}/${OWNER}/${IMAGE_NAME}:${TAG}"

if [[ -n "${CR_PAT:-}" ]]; then
  printf '%s' "$CR_PAT" | docker login "$REGISTRY" -u "$OWNER" --password-stdin
else
  echo "CR_PAT is not set; using existing Docker credentials for $REGISTRY."
fi

docker tag "$SOURCE_IMAGE" "$TARGET_IMAGE"
docker push "$TARGET_IMAGE"

echo "Pushed: $TARGET_IMAGE"
