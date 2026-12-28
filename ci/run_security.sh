#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

REPORT_DIR="${REPORT_DIR:-$ROOT/reports}"
case "$REPORT_DIR" in
  "$ROOT"/*) REPORT_REL="${REPORT_DIR#"$ROOT"/}" ;;
  *)
    echo "[FAIL] REPORT_DIR must be inside $ROOT"
    exit 2
    ;;
esac

GITLEAKS_IMAGE="${GITLEAKS_IMAGE:-zricethezav/gitleaks:v8.21.2}"
TRIVY_IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.76.2}"
USER_SPEC="$(id -u):$(id -g)"

mkdir -p "$REPORT_DIR" .trivy-cache
export TRIVY_CACHE_DIR="${TRIVY_CACHE_DIR:-$ROOT/.trivy-cache}"
NPM_AUDIT="${SKILL_NPM_AUDIT:-0}"

status=0

echo "== gitleaks =="
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks detect --source . --no-git --redact || status=1
elif command -v docker >/dev/null 2>&1; then
  docker run --rm \
    -v "$ROOT:/repo" \
    "$GITLEAKS_IMAGE" detect \
    --source /repo \
    --no-git \
    --redact || status=1
else
  echo "[SKIP] gitleaks not available"
fi

if [[ "$NPM_AUDIT" == "1" ]] && command -v npm >/dev/null 2>&1; then
  echo "== npm audit (online opt-in) =="
  npm audit --audit-level=high || status=1
else
  echo "[SKIP] npm audit（离线默认跳过；依赖漏洞由 Trivy 的 lockfile 扫描负责；联网可设 SKILL_NPM_AUDIT=1）"
fi

echo "== Trivy vulnerability / misconfig =="
if command -v trivy >/dev/null 2>&1; then
  trivy fs \
    --skip-dirs .git \
    --skip-dirs node_modules \
    --skip-dirs .venv-harness \
    --skip-dirs .harness \
    --skip-dirs reports \
    --scanners vuln,misconfig \
    --include-dev-deps \
    --skip-db-update \
    --skip-check-update \
    --format sarif \
    --output "$REPORT_REL/trivy.sarif" \
    . || status=1

  echo "== Trivy SBOM =="
  trivy fs \
    --skip-dirs .git \
    --skip-dirs node_modules \
    --skip-dirs .venv-harness \
    --skip-dirs .harness \
    --skip-dirs reports \
    --format cyclonedx \
    --include-dev-deps \
    --skip-db-update \
    --skip-check-update \
    --output "$REPORT_REL/sbom.cdx.json" \
    . || status=1
elif command -v docker >/dev/null 2>&1; then
  docker run --rm \
    -v "$ROOT:/repo" \
    -v "$ROOT/.trivy-cache:/tmp/trivy" \
    --user "$USER_SPEC" \
    -e TRIVY_CACHE_DIR=/tmp/trivy \
    "$TRIVY_IMAGE" fs \
    --skip-dirs /repo/.git \
    --skip-dirs /repo/node_modules \
    --skip-dirs /repo/.venv-harness \
    --skip-dirs /repo/.harness \
    --skip-dirs /repo/reports \
    --scanners vuln,misconfig \
    --include-dev-deps \
    --format sarif \
    --output "/repo/$REPORT_REL/trivy.sarif" \
    /repo || status=1

  echo "== Trivy SBOM =="
  docker run --rm \
    -v "$ROOT:/repo" \
    -v "$ROOT/.trivy-cache:/tmp/trivy" \
    --user "$USER_SPEC" \
    -e TRIVY_CACHE_DIR=/tmp/trivy \
    "$TRIVY_IMAGE" fs \
    --skip-dirs /repo/.git \
    --skip-dirs /repo/node_modules \
    --skip-dirs /repo/.venv-harness \
    --skip-dirs /repo/.harness \
    --skip-dirs /repo/reports \
    --format cyclonedx \
    --include-dev-deps \
    --output "/repo/$REPORT_REL/sbom.cdx.json" \
    /repo || status=1
else
  echo "[SKIP] trivy not available"
fi

exit "$status"
