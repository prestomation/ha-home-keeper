#!/usr/bin/env bash
# The noise-budget tier (tests/noise). It starts its own Home Assistant on a temporary
# copy of the integration fixture with the noise probe added, runs the scenarios, and
# stops it again. The scenarios add tasks, change options and the language, so they
# never run on the committed fixture, which the other tiers share.
#
#   bash ci/test-noise.sh                      # check against tests/noise/baseline.json
#   HK_NOISE_UPDATE=1 bash ci/test-noise.sh    # write the measured numbers as budgets
#   KEEP_UP=1 bash ci/test-noise.sh            # leave the container running after
#
# Arguments go to pytest. The scenarios share state and run in file order, so select
# a part with -k only to read its numbers, not to check it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$(mktemp -d "${TMPDIR:-/tmp}/hk-noise-config.XXXXXX")"
COMPOSE=(docker compose --project-name hk-noise -f "$ROOT/tests/integration/docker-compose.yml")
export HA_CONFIG="$CONFIG"
# Python dev mode in the container, so the log gate (ci/check_ha_log.py) can see a
# blocking call. It changes timing only, never the counts that the probe reads.
export HK_DEVMODE="${HK_DEVMODE:-1}"

# Home Assistant runs as root in the container and writes root-owned files into the
# config dir, so a runner user cannot always remove them. A container removes them,
# and the host dir, which is the runner's, goes after. A cleanup that fails never
# changes the exit code of the tests.
remove_config() {
  rm -rf "$CONFIG" 2>/dev/null && return 0
  docker run --rm -v "$CONFIG:/config" --entrypoint /bin/sh \
    "ghcr.io/home-assistant/home-assistant:${HA_TAG:-stable}" \
    -c 'rm -rf /config/* /config/.[!.]* /config/..?*' >/dev/null 2>&1
  rm -rf "$CONFIG"
}

cleanup() {
  local status=$?
  if [ "${KEEP_UP:-0}" != "1" ]; then
    "${COMPOSE[@]}" down -v >/dev/null 2>&1 || true
    remove_config || echo "[noise] could not remove $CONFIG"
  else
    echo "[noise] container left running; config in $CONFIG"
  fi
  exit "$status"
}
trap cleanup EXIT

# The fixture minus its runtime files, plus the probe as a custom integration.
cp -a "$ROOT/tests/integration/ha_config/." "$CONFIG/"
(cd "$ROOT/tests/integration/ha_config" && git ls-files --others --ignored --exclude-standard) \
  | while read -r f; do rm -rf "${CONFIG:?}/$f"; done
# The fixture dates are fixed, so a task with a time limit ("also every 6 months") turns due
# on a calendar day and the cold start then fires its events. Move the last completion of
# such a task, and the last replacement of such a part, to 30 days ago, in the copy only,
# so the run does not depend on the date.
# The calendar entity is on while an event is in progress, so an event that starts or ends
# in the run adds a logbook row to the scenario of that moment. Move the time of day of each
# fixed task to 12 hours from now, so no event is near and an extra row is always a fault.
python3 - "$CONFIG/.storage/home_keeper" <<'PY'
import json
import sys
from datetime import UTC, datetime, timedelta

path = sys.argv[1]
with open(path, encoding="utf-8") as f:
    doc = json.load(f)
ago = datetime.now(UTC) - timedelta(days=30)
stamp = ago.isoformat()


def walk(node):
    if isinstance(node, dict):
        if node.get("replace_also_every") and node.get("last_replaced"):
            node["last_replaced"] = ago.date().isoformat()
        for value in node.values():
            walk(value)
    elif isinstance(node, list):
        for value in node:
            walk(value)


walk(doc["data"])
for task in doc["data"]["tasks"].values():
    if task.get("recurrence_type") == "fixed":
        anchor = datetime.fromisoformat(task["anchor"]).astimezone(UTC)
        far = datetime.now(UTC) + timedelta(hours=12)
        task["anchor"] = datetime.combine(anchor.date(), far.timetz()).isoformat()
    if (task.get("sensor") or {}).get("also_every") and task.get("completions"):
        task["last_completed"] = stamp
        task["completions"][-1]["ts"] = stamp
with open(path, "w", encoding="utf-8") as f:
    json.dump(doc, f, indent=2)
PY
mkdir -p "$CONFIG/custom_components"
cp -a "$ROOT/tests/noise/hk_noise_probe" "$CONFIG/custom_components/"
printf '\nhk_noise_probe:\n' >> "$CONFIG/configuration.yaml"
# Debug logging from Home Keeper costs time and adds nothing here.
sed -i 's/custom_components.home_keeper: debug/custom_components.home_keeper: info/' \
  "$CONFIG/configuration.yaml"

"${COMPOSE[@]}" up -d
echo "[noise] Home Assistant ${HA_TAG:-stable} is starting on $CONFIG"

# Same plugin flags as ci/test-python-integration.sh: this lane drives a real
# container over HTTP, so pytest-socket and the in-process HA plugin must be off.
status=0
(cd "$ROOT/tests/noise" && python -m pytest . -v -rxX --tb=short \
  -p no:socket -p no:pytest_socket -p no:pytest_homeassistant "$@") || status=$?
if [ "$status" != "0" ]; then
  "${COMPOSE[@]}" logs homeassistant 2>&1 | grep -E "ERROR|Traceback" | tail -40 || true
fi
exit "$status"
