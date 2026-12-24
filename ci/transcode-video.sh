#!/usr/bin/env bash
# Make the published walkthrough media from the raw recordings, and check their size.
#
# Usage: bash ci/transcode-video.sh DIR
#
# For each <tour>.webm in DIR:
#   <tour>.mp4  — the full tour at its real speed (h264, faststart). This is the one to
#                 watch: a browser and a phone can pause it and move in it.
#   <tour>.gif  — a sped-up preview for the PR comment. It links to the mp4.
#
# Each push of each PR adds these files to the history of gh-pages, and Git keeps them
# there after the preview is gone. So each file has a size limit, and a file above its
# limit fails the script.
set -euo pipefail

DIR="${1:?usage: transcode-video.sh DIR}"

# tour:gif_width:gif_speed. The phone tour is short, so it needs less speed.
VARIANTS="${VARIANTS:-walkthrough:640:8 walkthrough-phone:300:4}"
# Frames each second of the sped-up gif. 2 lets the eye read each frame.
GIF_FPS="${GIF_FPS:-2}"
MP4_FPS="${MP4_FPS:-12}"
MP4_CRF="${MP4_CRF:-30}"
# Limits in bytes. A recording of 283 s gives a gif of about 3.2 MB and an mp4 of about
# 4.9 MB. To pass a limit, shorten the tour. Do not raise the limit.
MAX_GIF_BYTES="${MAX_GIF_BYTES:-5000000}"
MAX_MP4_BYTES="${MAX_MP4_BYTES:-8000000}"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[transcode-video] ffmpeg is required (webm -> mp4/gif). Install it and retry." >&2
  exit 1
fi

PALETTE="$(mktemp --suffix=.png)"
trap 'rm -f "$PALETTE"' EXIT

too_large=0
check_size() { # FILE LIMIT
  local size
  size="$(wc -c < "$1")"
  echo "[transcode-video]   $(basename "$1"): $size bytes (limit $2)"
  if [ "$size" -gt "$2" ]; then
    echo "::error::$(basename "$1") is $size bytes. The limit is $2. Shorten the tour."
    too_large=1
  fi
}

produced=""
for variant in $VARIANTS; do
  IFS=: read -r name width speed <<< "$variant"
  webm="$DIR/$name.webm"

  # The tours are 2 independent tests. A missing recording does not discard the other
  # tour. No recording at all is an error.
  if [ ! -f "$webm" ]; then
    echo "[transcode-video] no recording at $webm — skipping $name" >&2
    continue
  fi

  echo "[transcode-video] $name: mp4..."
  # yuv420p needs even dimensions, so the scale filter rounds an odd one down.
  ffmpeg -nostdin -y -loglevel error -i "$webm" \
    -vf "fps=$MP4_FPS,scale=trunc(iw/2)*2:trunc(ih/2)*2" \
    -c:v libx264 -preset veryslow -crf "$MP4_CRF" -pix_fmt yuv420p \
    -movflags +faststart -an "$DIR/$name.mp4"

  echo "[transcode-video] $name: gif at ${speed}x speed..."
  # No dither: the panel has flat colours, and dither noise makes the file much larger.
  filter="setpts=PTS/$speed,fps=$GIF_FPS,scale=$width:-1:flags=lanczos"
  ffmpeg -nostdin -y -loglevel error -i "$webm" -vf "$filter,palettegen" "$PALETTE"
  ffmpeg -nostdin -y -loglevel error -i "$webm" -i "$PALETTE" \
    -lavfi "${filter}[x];[x][1:v]paletteuse=dither=none:diff_mode=rectangle" "$DIR/$name.gif"

  check_size "$DIR/$name.mp4" "$MAX_MP4_BYTES"
  check_size "$DIR/$name.gif" "$MAX_GIF_BYTES"
  produced="$produced $name"
done

if [ -z "$produced" ]; then
  echo "[transcode-video] no recordings found in $DIR at all" >&2
  exit 1
fi
if [ "$too_large" -ne 0 ]; then
  exit 1
fi
echo "[transcode-video] done:$produced"
