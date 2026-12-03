#!/usr/bin/env bash
# Run the Bombadil specification against a fresh Home Assistant.
#
# For each target and width: copy the fixture to a temp dir, start Home
# Assistant on it, log in through the e2e global setup, run Bombadil for the time
# limit, and stop Home Assistant. Each run starts from the same data, so a trace
# can be replayed. The committed fixture is never written.
#
# Usage:
#   bash tests/bombadil/harness/run.sh [--minutes N] [--targets panel,card] [--widths desktop,phone]
#                              [--out DIR] [--reproduce TRACE]
# The product config is tests/bombadil/targets.json (BMB_CONFIG sets another).
# Exit status: 0 no violation, 3 a violation, 1 an error.
set -euo pipefail

# HERE is the tool folder (tests/bombadil). This script lives in its harness/.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
CONFIG="${BMB_CONFIG:-$HERE/targets.json}"
MINUTES=5
TARGETS=""
WIDTHS=""
OUT="$HERE/out"
REPRODUCE=""
# A run that ends with "no actions available" starts again at most this many times.
MAX_RESTARTS=5
while [ $# -gt 0 ]; do
  case "$1" in
    --minutes) MINUTES="$2"; shift 2 ;;
    --targets) TARGETS="$2"; shift 2 ;;
    --widths) WIDTHS="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --reproduce) REPRODUCE="$2"; shift 2 ;;
    *) echo "run.sh: unknown option $1" >&2; exit 1 ;;
  esac
done

case "$MINUTES" in
  '' | *[!0-9]* | 0 | 00*) echo "run.sh: --minutes must be a whole number above 0" >&2; exit 1 ;;
esac

cfg() { jq -r "$1" "$CONFIG"; }
SPEC="$HERE/$(cfg .spec)"
COMPOSE_DIR="$ROOT/$(cfg .compose_dir)"
FIXTURE="$ROOT/$(cfg .fixture)"
HA_URL="$(cfg .ha_url)"
[ -n "$TARGETS" ] || TARGETS="$(cfg '.targets | keys_unsorted | join(",")')"
[ -n "$WIDTHS" ] || WIDTHS="$(cfg '.widths | keys_unsorted | join(",")')"
mkdir -p "$OUT"

# Bombadil reads CHROME. CI sets it; locally use the pre-installed Chromium.
if [ -z "${CHROME:-}" ]; then
  CHROME="$(ls /opt/pw-browsers/chromium-*/chrome-linux*/chrome 2>/dev/null | sort | tail -1 || true)"
  export CHROME
fi
[ -d "$HERE/node_modules" ] || (cd "$HERE" && npm ci --no-audit --no-fund)
[ -d "$ROOT/tests/e2e/node_modules" ] || (cd "$ROOT/tests/e2e" && npm ci --no-audit --no-fund)

WORK=""
# Stop Home Assistant and delete the fixture copy. A clean-up error must never change the
# exit status of a run, so each step here is allowed to fail.
stop_ha() {
  (cd "$COMPOSE_DIR" && HA_CONFIG="${WORK:-/nonexistent}" docker compose down -v >/dev/null 2>&1) || true
  if [ -n "$WORK" ]; then
    # The container runs as root, so the files it wrote in the bind mount belong to root.
    # On a CI runner the job user cannot delete them. Give them back to this user with
    # the Home Assistant image, which is already pulled (as in ci/reset-e2e-ha.sh).
    if find "$WORK" ! -user "$(id -u)" -print -quit 2>/dev/null | grep -q .; then
      docker run --rm --entrypoint chown -v "$WORK:/config" \
        "ghcr.io/home-assistant/home-assistant:${HA_TAG:-stable}" \
        -R "$(id -u):$(id -g)" /config >/dev/null 2>&1 || true
    fi
    rm -rf "$WORK" || echo "run.sh: could not delete $WORK (ignored)" >&2
  fi
  WORK=""
  return 0
}
trap stop_ha EXIT

start_ha() {
  stop_ha
  WORK="$(mktemp -d)"
  cp -a "$FIXTURE/." "$WORK/"
  (cd "$COMPOSE_DIR" && HA_CONFIG="$WORK" docker compose up -d >/dev/null 2>&1)
  local http_code=""
  for _ in $(seq 1 90); do
    http_code="$(curl -s -o /dev/null -w '%{http_code}' "$HA_URL/api/" || true)"
    if [ "$http_code" = 200 ] || [ "$http_code" = 401 ]; then break; fi
    sleep 2
  done
  if [ "$http_code" != 200 ] && [ "$http_code" != 401 ]; then
    echo "run.sh: Home Assistant did not start in 180 s (HTTP $http_code)" >&2
    (cd "$COMPOSE_DIR" && HA_CONFIG="$WORK" docker compose logs homeassistant) >&2 || true
    exit 1
  fi
  # The e2e global setup onboards, waits for the integration and logs in.
  (cd "$ROOT/tests/e2e" && CHROMIUM_EXEC="${CHROMIUM_EXEC:-$CHROME}" \
    npx playwright test --config "$HERE/harness/auth.config.ts" --pass-with-no-tests >/dev/null)
  node "$HERE/harness/tokens.mjs" >/dev/null
}

status=0
TRACES=()
IFS=',' read -r -a target_list <<<"$TARGETS"
IFS=',' read -r -a width_list <<<"$WIDTHS"
for target in "${target_list[@]}"; do
  path="$(cfg ".targets.\"$target\".path")"
  allow=()
  while IFS= read -r pattern; do allow+=(--allow-url "$HA_URL$pattern"); done \
    < <(cfg ".targets.\"$target\".allow[]")
  allow+=(--allow-url "$HA_URL/auth/*")
  for width in "${width_list[@]}"; do
    w="$(cfg ".widths.\"$width\"[0]")"
    h="$(cfg ".widths.\"$width\"[1]")"
    run_start=$SECONDS
    attempt=1
    while :; do
      name="$target-$width-$(date -u +%Y%m%dT%H%M%S)"
      echo "[bombadil] $name: starting Home Assistant on a fresh fixture"
      start_ha
      mode=(--time-limit "${MINUTES}m")
      if [ -n "$REPRODUCE" ]; then
        mode=(--reproduce "$REPRODUCE")
        echo "[bombadil] $name: replay of $REPRODUCE"
      else
        # After a restart, run only for the time that is left.
        left=$(((MINUTES * 60 - (SECONDS - run_start) + 59) / 60))
        mode=(--time-limit "${left}m")
        echo "[bombadil] $name: $left min"
      fi
      set +e
      (cd "$HERE" && npx bombadil browser test "$HA_URL$path" "$SPEC" \
        --headless --no-sandbox --width "$w" --height "$h" "${allow[@]}" "${mode[@]}" \
        --output-path "$OUT/$name.bin" --output-path-overwrite) >"$OUT/$name.log" 2>&1
      code=$?
      set -e
      echo "[bombadil] $name: exit $code"
      # Keep the Home Assistant log next to the trace, for a finding on the backend.
      (cd "$COMPOSE_DIR" && HA_CONFIG="$WORK" docker compose logs homeassistant) \
        >"$OUT/$name.ha.log" 2>&1 || true
      [ -f "$OUT/$name.bin" ] && TRACES+=("$OUT/$name.bin")
      # Bombadil offers no action on
      # about:blank, for example after a Back. It then stops with this error. It is not a finding
      # (a page of the product always has the Wait action). Start again on a fresh
      # Home Assistant for the time that is left.
      if [ "$code" = 1 ] && [ -z "$REPRODUCE" ] && grep -q '^Error: no actions available' "$OUT/$name.log"; then
        left=$(((MINUTES * 60 - (SECONDS - run_start)) / 60))
        if [ "$left" -lt 1 ]; then
          echo "[bombadil] $name: no actions available; the time limit is almost reached"
          break
        fi
        if [ "$attempt" -lt "$MAX_RESTARTS" ]; then
          echo "[bombadil] $name: no actions available (page outside the product); starting again"
          attempt=$((attempt + 1))
          continue
        fi
        echo "[bombadil] $name: no actions available $MAX_RESTARTS times; giving up" >&2
      fi
      # 0 is a clean run and 2 is a violation. Any other code is a harness error.
      if [ "$code" != 0 ] && [ "$code" != 2 ]; then
        tail -20 "$OUT/$name.log" >&2
        status=1
      fi
      break
    done
  done
done
stop_ha

if [ "${#TRACES[@]}" -gt 0 ]; then
  set +e
  (cd "$HERE" && node harness/summary.mjs "${TRACES[@]}" --markdown "$OUT/summary.md")
  sum=$?
  set -e
  [ "$sum" = 3 ] && [ "$status" = 0 ] && status=3
  [ "$sum" = 1 ] && status=1
fi
exit "$status"
