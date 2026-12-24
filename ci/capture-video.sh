#!/usr/bin/env bash
# Capture the Home Keeper panel *video* walkthrough and transcode it for embedding.
#
# Produces, under docs/videos/ (override with VIDEO_DIR):
#   <tour>.webm  — raw Chromium recording (intermediate)
#   <tour>.mp4   — the full tour at its real speed
#   <tour>.gif   — a sped-up preview for the PR comment, which links to the mp4
# ci/transcode-video.sh makes the mp4 and the gif, and fails if one is too large.
#
# One <tour> per entry in walkthrough.capture.ts's TOURS table: `walkthrough` (the
# desktop layout) and `walkthrough-phone`.
#
# Assumes (same as ci/test-e2e.sh): the Home Assistant Docker container is already
# running on $HA_URL, the panel JS is built, and Chromium is installed. The quickest
# way to satisfy that is to leave HA up first:
#   KEEP_UP=1 bash ci/e2e-up.sh        # build panel + start HA (and run the suite)
#   bash ci/capture-video.sh           # then capture the video
#
# In the Claude Code remote environment, point Playwright at the pre-installed
# Chromium (the CDN is blocked) — playwright.config.ts wires CHROMIUM_EXEC up:
#   CHROMIUM_EXEC=$(ls /opt/pw-browsers/chromium-*/chrome-linux/chrome | head -1) \
#     bash ci/capture-video.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

VIDEO_DIR="${VIDEO_DIR:-$ROOT/docs/videos}"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[capture-video] ffmpeg is required (transcodes webm -> mp4/gif). Install it and retry." >&2
  exit 1
fi

mkdir -p "$VIDEO_DIR"

echo "[capture-video] recording walkthrough (Playwright)..."
( cd tests/e2e
  if [ ! -d node_modules ]; then npm ci 2>/dev/null || npm install --no-audit --no-fund; fi
  VIDEO_DIR="$VIDEO_DIR" npx playwright test --config=walkthrough.config.ts )

# Each tour records its own WebM (see the TOURS table in walkthrough.capture.ts).
bash ci/transcode-video.sh "$VIDEO_DIR"
