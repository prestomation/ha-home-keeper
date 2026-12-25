#!/usr/bin/env python3
"""Run the HACS validation, and run it again only when HACS could not read hacs.json.

HACS downloads ``hacs.json`` from raw.githubusercontent.com. When the download fails,
for example with a 404, a 5xx or a closed connection, HACS drops the error. It then
reports the same text as for a file that is not JSON: "The repository has an invalid
'hacs.json' file". The ``hacs/action`` step gives a later step no output to read, so
this script runs the same container and reads its output.

A failed read has all of these signs, and only then does the script try again:

- The hacsjson check is the only check that failed.
- Its text is the one above. A file with a wrong key or value gives a different text.
- ``hacs.json`` in the checkout is a JSON object, so the text cannot be about the file.

Every other failure ends the run at once. The last attempt always decides, so a check
that never passes is always an error.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# The image that hacs/action runs.
IMAGE = "ghcr.io/hacs/action:main"
MANIFEST = Path(__file__).resolve().parents[1] / "hacs.json"
# The seconds to wait before each new attempt.
WAITS = (20, 60)

FAILED_CHECK = re.compile(r"<Validation (\S+)> failed:\s+(.*?)\s+\(More info")
UNREADABLE = ("hacsjson", "The repository has an invalid 'hacs.json' file")


def is_json_object(path: Path) -> bool:
    try:
        return isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
    except (OSError, ValueError):
        return False


def is_failed_read(output: str, manifest: Path) -> bool:
    """Say if the only failure is that HACS could not read a good hacs.json."""
    return FAILED_CHECK.findall(output) == [UNREADABLE] and is_json_object(manifest)


def run_hacs() -> tuple[int, str]:
    event = os.environ["GITHUB_EVENT_PATH"]
    command = ["docker", "run", "--rm", "--volume", f"{event}:{event}:ro"]
    # A name with no value takes the value from this process, so the token is not in
    # the command line.
    for name in (
        "INPUT_CATEGORY",
        "INPUT_GITHUB_TOKEN",
        "GITHUB_ACTOR",
        "GITHUB_EVENT_PATH",
        "GITHUB_REPOSITORY",
    ):
        command += ["--env", name]
    done = subprocess.run(
        [*command, IMAGE],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout


def main() -> int:
    for wait in (*WAITS, None):
        code, output = run_hacs()
        if code == 0 or wait is None or not is_failed_read(output, MANIFEST):
            print(output, flush=True)
            return code
        # GitHub shows an ERROR line as an error on the run. This one is not final.
        print(output.replace("::ERROR::", "::WARNING::"), flush=True)
        print(
            f"::warning::HACS could not read hacs.json. New attempt in {wait} seconds.",
            flush=True,
        )
        time.sleep(wait)
    raise AssertionError("the last attempt always returns")


if __name__ == "__main__":
    sys.exit(main())
