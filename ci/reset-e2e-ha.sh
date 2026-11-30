#!/usr/bin/env bash
# Start the e2e Home Assistant again on a clean copy of the seeded fixture.
#
# ci/capture-docs.sh runs it before each capture, so a capture never sees what an
# earlier one left. It stops the container, restores tests/integration/ha_config from
# git, moves the fixture dates to today (ci/shift_fixture_dates.py), starts the
# container and waits for the API. HA_TAG picks the Home Assistant image, as in e2e.
#
# It discards local changes under tests/integration/ha_config. Commit them first.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
MANIFEST="${MANIFEST:-docs/image-manifest.json}"
HA_URL="${HA_URL:-http://localhost:8123}"

(cd tests/integration && docker compose down -v >/dev/null 2>&1) || true
# The container runs as root, so the files it wrote in the bind mount belong to root.
# On a CI runner the job user then cannot delete them. Give them back to this user
# with the Home Assistant image, which is already pulled.
if [ -d tests/integration/ha_config ] &&
  find tests/integration/ha_config ! -user "$(id -u)" -print -quit | grep -q .; then
  docker run --rm --entrypoint chown \
    -v "$ROOT/tests/integration/ha_config:/config" \
    "ghcr.io/home-assistant/home-assistant:${HA_TAG:-stable}" \
    -R "$(id -u):$(id -g)" /config
fi
# 1. Delete what Home Assistant writes (ignored files: the database, the logs, .storage
#    files that are not seeded). 2. Restore the seeded files. 3. Delete the files that a
#    capture uploads under home_keeper/ (documents, photos): they are untracked, not
#    ignored. Untracked files in other folders stay.
git clean -fdXq tests/integration/ha_config/
git checkout -q -- tests/integration/ha_config/
git clean -fdq tests/integration/ha_config/home_keeper/
python3 ci/shift_fixture_dates.py --manifest "$MANIFEST"
(cd tests/integration && docker compose up -d >/dev/null)

# The API answers before the start is complete. Until then the frontend shows a
# "Wrapping up startup" toast, which lands on the first shots. Wait for the log line
# that ends the start (the e2e config logs at info level).
for _ in $(seq 1 180); do
  code=$(curl -s -o /dev/null -w "%{http_code}" "$HA_URL/api/" 2>/dev/null || true)
  if { [ "$code" = "200" ] || [ "$code" = "401" ]; } &&
    (cd tests/integration && docker compose logs homeassistant 2>/dev/null) |
      grep -q "Home Assistant initialized in"; then
    exit 0
  fi
  sleep 1
done
echo "[reset-e2e-ha] Home Assistant did not start in 180 s" >&2
(cd tests/integration && docker compose logs homeassistant | tail -100) >&2
exit 1
