#!/usr/bin/env bash
# Run the captures that make the guide images, and check what they wrote.
#
# Usage: bash ci/capture-docs.sh OUT_DIR [I/N]
#   OUT_DIR  where the PNG files go (made if missing)
#   I/N      run only shard I of N of the captures (see ci/check_images.py --shard)
#
# Assumes that the panel JS is built (ci/build-panel.sh) and that Playwright has a
# Chromium. Before each capture the script runs $CAPTURE_RESET (default
# `bash ci/reset-e2e-ha.sh`), which starts Home Assistant on a clean fixture, so a
# capture never sees what an earlier one left. Set CAPTURE_RESET=true to keep a
# running Home Assistant as it is. At the end the script stops that Home Assistant and
# restores the fixture, unless KEEP_UP=1.
#
# docs/image-manifest.json names the captures. Each capture runs with its own config
# (tests/e2e/<capture>.config.ts) and with CI=true, so a failed test runs 2 more times
# and keeps a trace. With no shard, the script then checks that each guide image is in
# OUT_DIR. A shard checks only its own captures; the build job checks the whole set.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$(realpath -m "${1:?usage: capture-docs.sh OUT_DIR [I/N]}")"
SHARD="${2:-}"
MANIFEST="${MANIFEST:-docs/image-manifest.json}"
CAPTURE_RESET="${CAPTURE_RESET:-bash ci/reset-e2e-ha.sh}"
cd "$ROOT"
mkdir -p "$OUT"

cleanup() {
  if [ "${KEEP_UP:-0}" != "1" ] && [ "$CAPTURE_RESET" != "true" ]; then
    (cd tests/integration && docker compose down -v >/dev/null 2>&1) || true
    git clean -fdXq tests/integration/ha_config/ || true
    git checkout -q -- tests/integration/ha_config/ || true
  fi
}
trap cleanup EXIT

mapfile -t CAPTURES < <(python3 ci/check_images.py --manifest "$MANIFEST" --list-captures \
  ${SHARD:+--shard "$SHARD"})
echo "[capture-docs] ${#CAPTURES[@]} captures${SHARD:+ (shard $SHARD)}: ${CAPTURES[*]}"

failed=()
for cap in "${CAPTURES[@]}"; do
  start=$(date +%s)
  if ! $CAPTURE_RESET; then
    echo "[capture-docs] FAIL $cap: Home Assistant did not start"
    failed+=("$cap")
    continue
  fi
  if (cd tests/e2e && SHOT_DIR="$OUT" CI=true npx playwright test \
        --config="$cap.config.ts" --output="test-results/$cap" --reporter=list); then
    echo "[capture-docs] OK   $cap ($(( $(date +%s) - start ))s)"
  else
    echo "[capture-docs] FAIL $cap ($(( $(date +%s) - start ))s)"
    failed+=("$cap")
  fi
done

if [ "${#failed[@]}" -gt 0 ]; then
  for cap in "${failed[@]}"; do
    shots=$(python3 - "$MANIFEST" "$cap" <<'PY'
import json, sys
images = json.load(open(sys.argv[1], encoding="utf-8"))["images"]
print(" ".join(n for n, e in sorted(images.items()) if e.get("capture") == sys.argv[2]))
PY
)
    msg="capture $cap failed after 2 retries. Guide images: $shots. Trace: tests/e2e/test-results/$cap"
    echo "[capture-docs] $msg"
    [ -n "${GITHUB_ACTIONS:-}" ] && echo "::error file=tests/e2e/$cap.capture.ts::$msg"
  done
  exit 1
fi

if [ -z "$SHARD" ]; then
  python3 ci/check_images.py --manifest "$MANIFEST" --produced "$OUT"
fi
