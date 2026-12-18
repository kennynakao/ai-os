#!/bin/bash
# Keep the Mac app's stdout contract to a single, verified local URL.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin:/usr/bin:/bin:$PATH"
fail() { printf '%s\n' "$1" >&2; exit 1; }
command -v docker >/dev/null || fail "Install Docker Desktop for the optional example. The Mac workspace works without it."
endpoint=${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}
[[ $endpoint == unix:///* ]] || fail "Choose the local Docker Desktop context before starting the example."
# Pin the exact local daemon even if another window changes the default context.
unset BUILDX_BUILDER BUILDKIT_HOST DOCKER_CONTEXT DOCKER_HOST COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES
engine=(docker --host "$endpoint")
if ! "${engine[@]}" info --format '{{.ServerVersion}}' >/dev/null 2>&1; then
    if [[ $(uname) == Darwin ]] && [[ -d /Applications/Docker.app ]]; then
        open -g -a Docker
        for ((i=0; i<60; ++i)); do
            if "${engine[@]}" info --format '{{.ServerVersion}}' >/dev/null 2>&1; then break; fi
            sleep 2
        done
    fi
    "${engine[@]}" info --format '{{.ServerVersion}}' >/dev/null 2>&1 || fail "Start Docker Desktop and try again."
fi
project=ai-os-mac-example
compose=("${engine[@]}" compose --project-name "$project" --env-file /dev/null -f "$PWD/compose.yaml")
# Reopening the same app should neither rebuild nor interrupt an active example.
export LC_ALL=C
AIOS_DEMO_VERSION=$(shasum -a 256 Dockerfile Dockerfile.dockerignore compose.yaml demo.py \
    ../../system/*.py ../../web/*.{js,css,svg,webp,html,ttf,txt} | shasum -a 256 | awk '{print $1}')
export AIOS_DEMO_VERSION
ready=0
ids=$("${engine[@]}" ps -aq --filter "label=com.docker.compose.project=$project")
for id in $ids; do
    [[ $("${engine[@]}" inspect -f '{{index .Config.Labels "local.ai-os.example"}}' "$id") == 1 ]] || fail "Another Docker project has the example name. Nothing changed."
    info=$("${engine[@]}" inspect -f '{{index .Config.Labels "local.ai-os.sources"}}:{{.State.Status}}:{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id")
    if [[ "$info" == "$AIOS_DEMO_VERSION:running:healthy" ]]; then ready=1; fi
done
case "${1:-start}" in
  stop) "${compose[@]}" stop >&2; exit 0 ;;
  start) ;;
  *) fail 'Usage: launch.sh [start|stop]' ;;
esac
if (( !ready )); then
    # A terminated app should cancel the Compose client too.
    "${compose[@]}" build --builder default workspace >&2 &
    client=$!
    trap 'kill -TERM "$client" 2>/dev/null || true; exit 143' INT TERM
    wait "$client"
    "${compose[@]}" up -d --no-build --wait --wait-timeout 90 >&2 &
    client=$!
    wait "$client"
    trap - INT TERM
fi
address=$("${compose[@]}" port workspace 8765)
[[ $address =~ ^127\.0\.0\.1:[0-9]+$ ]] || fail "Docker did not return a private port."
curl --noproxy '*' --max-time 5 -fsS "http://$address/api/health" | grep -Eq '"app": *"ai-os"' || fail "Could not verify the local AI OS service."
printf 'http://%s\n' "$address"
