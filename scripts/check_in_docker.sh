#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

IMAGE="${CHECK_IMAGE:-skill-checker:local}"
NAME="${CHECK_CONTAINER:-skill-check}"
DETACH="${DETACH:-0}"
API_BASE="${SKILL_API_BASE:-http://host.docker.internal:8086/v1}"
API_KEY="${SKILL_API_KEY:-local-placeholder}"
MODEL="${SKILL_MODEL:-qwen3}"
JUDGE_BASE="${JUDGE_API_BASE:-$API_BASE}"
JUDGE_MODEL="${JUDGE_MODEL:-$MODEL}"
SESSION="${SKILL_SESSION:-skill-check-$$}"

if ! docker image inspect "$IMAGE" >/dev/null 2>&1 || [[ "${REBUILD:-0}" == "1" ]]; then
  echo "building $IMAGE ..."
  docker build -f adapters/sandbox/Dockerfile.checks -t "$IMAGE" "$ROOT"
fi

SOURCE_MOUNTS=()
TARGET_MOUNTS=()
TARGET_MOUNTS_RO=()
args=("$@")
ACTION="${args[0]:-}"
TARGET_ROOT=""
SKILL_NAME=""
for ((i = 0; i < ${#args[@]}; i++)); do
  if [[ "${args[i]}" == "--source" ]] && ((i + 1 < ${#args[@]})); then
    src="${args[i + 1]}"
    if [[ "$src" != /* ]]; then
      src="$PWD/$src"
    fi
    SOURCE_MOUNTS+=("-v" "$src:$src:ro")
  fi
  if [[ "${args[i]}" == "--targets" ]] && ((i + 1 < ${#args[@]})); then
    tgt="${args[i + 1]}"
    if [[ "$tgt" == /* ]]; then
      mkdir -p "$tgt"
    else
      mkdir -p "$tgt"
      tgt="$PWD/$tgt"
    fi
    TARGET_ROOT="$tgt"
    TARGET_MOUNTS+=("-v" "$tgt:$tgt")
    TARGET_MOUNTS_RO+=("-v" "$tgt:$tgt:ro")
  fi
  if [[ "${args[i]}" == "--skill" ]] && ((i + 1 < ${#args[@]})); then
    SKILL_NAME="${args[i + 1]}"
  fi
done

SCRIPT_TYPE=0
if [[ "$ACTION" != "init" && -n "$TARGET_ROOT" && -n "$SKILL_NAME" ]]; then
  manifest="$TARGET_ROOT/$SKILL_NAME/manifest.yaml"
  if [[ -f "$manifest" ]] && python3 -c '
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
match = re.search(r"(?m)^\s*type:\s*(\S+)", text)
sys.exit(0 if match and match.group(1) == "script" else 1)
' "$manifest"; then
    SCRIPT_TYPE=1
  fi
fi

if docker container inspect "$NAME" >/dev/null 2>&1; then
  docker rm -f "$NAME" >/dev/null
fi

ENV_ARGS=(
  -e SKILL_IN_DOCKER=1
  -e PYTHONUNBUFFERED=1
  -e SKILL_API_BASE="$API_BASE"
  -e SKILL_API_KEY="$API_KEY"
  -e SKILL_MODEL="$MODEL"
  -e JUDGE_API_BASE="$JUDGE_BASE"
  -e JUDGE_MODEL="$JUDGE_MODEL"
  -e SKILL_SESSION="$SESSION"
  -e SKILL_MANUAL_TIMEOUT="${SKILL_MANUAL_TIMEOUT:-7200}"
  -e SKILL_GARAK_TIMEOUT="${SKILL_GARAK_TIMEOUT:-7200}"
)

if (( SCRIPT_TYPE )); then
  python3 "$ROOT/scripts/skill_lock.py" --targets "$TARGET_ROOT" generate >/dev/null
  mkdir -p "$ROOT/reports"
  RUN_ARGS=(
    --network none
    --read-only
    --tmpfs /tmp:rw,size=64m
    --cap-drop ALL
    --security-opt no-new-privileges
    --memory 2g
    --cpus 2
    --pids-limit 256
    -v "$ROOT:/workspace:ro"
    -v "$ROOT/reports:/workspace/reports:rw"
    "${TARGET_MOUNTS_RO[@]}"
    "${ENV_ARGS[@]}"
    --user "$(id -u):$(id -g)"
    -w /workspace
    "$IMAGE"
    python scripts/release_assistant.py "$@"
  )
else
  RUN_ARGS=(
    --add-host host.docker.internal:host-gateway
    -v "$ROOT:/workspace"
    "${SOURCE_MOUNTS[@]}"
    "${TARGET_MOUNTS[@]}"
    "${ENV_ARGS[@]}"
    --user "$(id -u):$(id -g)"
    -w /workspace
    "$IMAGE"
    python scripts/release_assistant.py "$@"
  )
fi

if [[ "$DETACH" == "1" ]]; then
  docker run -d --name "$NAME" "${RUN_ARGS[@]}"
  echo "container: $NAME"
  echo "follow logs: docker logs -f $NAME"
  echo "cleanup: docker rm -f $NAME"
else
  exec docker run --rm --name "$NAME" "${RUN_ARGS[@]}"
fi
