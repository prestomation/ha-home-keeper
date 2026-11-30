#!/usr/bin/env python3
"""Move every date in the seeded fixture files by the days since the fixture epoch.

The guide images show relative text, such as "23 days overdue". The seeded tasks have
fixed dates, so that text changes each day. This script adds (today - epoch) days to
each ISO date and datetime in the files, so on each day the fixture looks the same as
on the epoch day. Each value keeps its UTC offset and its time of day. "Today" is the
UTC date, so the shift does not depend on the time zone of the runner. The real clock
still moves within the day, so a count of days can be 1 more late in a UTC day.

The docs build runs it before it starts Home Assistant. It changes the files in place:
run `git checkout -- <files>` after a local run.

Usage:
  python3 ci/shift_fixture_dates.py --epoch 2026-11-30 FILE [FILE ...]
  python3 ci/shift_fixture_dates.py --manifest docs/image-manifest.json

With --manifest, the files and the epoch come from its "fixture" object:
  "fixture": {"epoch": "2026-09-15", "files": ["path/to/store.json"]}

The script uses only the standard library, so another repository can copy it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

# A JSON string that holds only an ISO date or datetime.
TIME = r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?)?"
ZONE = r"(?:Z|[+-]\d{2}:\d{2})?"
ISO = re.compile(rf'"(\d{{4}}-\d{{2}}-\d{{2}})({TIME}{ZONE})"')


def shift_text(text: str, days: int) -> tuple[str, int]:
    count = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal count
        try:
            day = date.fromisoformat(m.group(1))
        except ValueError:
            return m.group(0)
        count += 1
        return f'"{(day + timedelta(days=days)).isoformat()}{m.group(2)}"'

    return ISO.sub(repl, text), count


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--epoch", help="the day the fixture dates are true for (YYYY-MM-DD)"
    )
    ap.add_argument(
        "--manifest", help="read the epoch and the files from this manifest"
    )
    ap.add_argument("--today", help="the day to move to (default: the UTC date now)")
    ap.add_argument("files", nargs="*")
    args = ap.parse_args(argv)

    epoch_text, files = args.epoch, list(args.files)
    if args.manifest:
        fixture = json.loads(Path(args.manifest).read_text(encoding="utf-8")).get(
            "fixture", {}
        )
        epoch_text = epoch_text or fixture.get("epoch")
        files += fixture.get("files", [])
    if not epoch_text or not files:
        ap.error("give an epoch and at least 1 file")
    epoch = date.fromisoformat(epoch_text)
    today = date.fromisoformat(args.today) if args.today else datetime.now(UTC).date()
    days = (today - epoch).days

    for name in files:
        path = Path(name)
        text = path.read_text(encoding="utf-8")
        new, count = shift_text(text, days)
        json.loads(new)  # the result must still be JSON
        path.write_text(new, encoding="utf-8")
        print(f"shift_fixture_dates: {name}: moved {count} dates by {days} days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
