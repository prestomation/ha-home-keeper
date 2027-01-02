#!/usr/bin/env python3
"""Tell a Home Keeper issue that a companion release fixed it, and close the issue.

The release job of a companion has a token for its own repository only, so it cannot
write here. ``companion-issues.yml`` runs this script each day with the token of this
repository. The script reads the public releases and the CHANGELOG of each companion,
finds ``Fixes prestomation/ha-home-keeper#N`` in the section of each published version,
and posts the comment of ``notify-issues``. ``ci/release-issues.py`` has the parser and
the comment text. A stable version also closes the issue.

The CHANGELOG text comes from another repository, so ``safe_text`` cleans it first.

    python3 ci/companion_issues.py          # dry run: print the plan, write nothing
    python3 ci/companion_issues.py --post   # comment and close
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

OWNER = "prestomation"
HOME = f"{OWNER}/ha-home-keeper"
# Only these repositories are read: the repository and the name that a user sees.
COMPANIONS = {
    "ha-home-keeper-battery-notes": "Home Keeper — Battery Notes",
    "ha-home-keeper-bambu-lab": "Home Keeper — Bambu Lab",
    "pawsistant": "Pawsistant",
    "ha-home-keeper-library": "Home Keeper Library",
    "ha-car-keeper": "Car Keeper",
}
MAX_ISSUES = 10
MAX_AGE = timedelta(days=30)
MAX_QUOTE = 1500
BOT = "github-actions[bot]"

_spec = importlib.util.spec_from_file_location(
    "release_issues", Path(__file__).with_name("release-issues.py")
)
assert _spec is not None and _spec.loader is not None
_release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_release)

_CLOSES = re.compile(
    rf"\b(?:{_release._CLOSING_WORDS})\s+{re.escape(HOME)}#(\d+)\b", re.IGNORECASE
)
_MARKER = re.compile(r"<!-- home-keeper-companion-release (\S+) (v\S+) -->")
_ALLOWED_URL = re.compile(
    r"https://(?:github\.com|prestomation\.github\.io)(?:/[A-Za-z0-9._~/#?=%+-]*)?"
)
# A Markdown link, or a bare URL that GitHub makes into a link.
_LINK = re.compile(
    r"\[(?P<text>[^\[\]]*)\]\((?P<dest>[^()\s]*)\)"
    r"|(?P<url>(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>()\[\]`]+)",
    re.IGNORECASE,
)
# A zero-width space after each of these stops a mention, an HTML tag or comment, a
# character reference and a link that _LINK did not read.
_ACTIVE = re.compile(r"@|<|&|\](?=\()")


class Fix(NamedTuple):
    """1 issue that 1 published version of a companion says it fixes."""

    repo: str
    version: str
    published: datetime
    number: int
    summary: str

    @property
    def rank(self) -> tuple[bool, tuple[int, ...]]:
        return rank(f"v{self.version}")


def rank(tag: str) -> tuple[bool, tuple[int, ...]]:
    """Sort key of a tag. A stable is above each beta, because it closes the issue."""
    key = _release.version_key(tag)
    return (False, ()) if key is None else (key[3] == 3, key)


def safe_text(text: str) -> str:
    """*text* with no mention, no HTML, and links to our own hosts only."""
    text = text if len(text) <= MAX_QUOTE else text[:MAX_QUOTE] + "…"
    out: list[str] = []
    end = 0
    for match in _LINK.finditer(text):
        out.append(_ACTIVE.sub("\\g<0>\u200b", text[end : match.start()]))
        end = match.end()
        if match["url"] is None:
            label = safe_text(match["text"])
            allowed = _ALLOWED_URL.fullmatch(match["dest"])
            out.append(f"[{label}]({match['dest']})" if allowed else label)
        else:
            url = match["url"].rstrip(".,;:!?*_'\"")
            tail = match["url"][len(url) :]
            out.append(
                (url if _ALLOWED_URL.fullmatch(url) else "(link removed)") + tail
            )
    out.append(_ACTIVE.sub("\\g<0>\u200b", text[end:]))
    return "".join(out)


def find_fixes(repo: str, releases: list[dict[str, Any]], changelog: str) -> list[Fix]:
    """The fixes that the published versions of *repo* name, 1 for each issue.

    A draft does not count, and a pre-release with a stable number waits until it is a
    full release. If more than 1 version names an issue, the highest rank wins.
    """
    best: dict[int, Fix] = {}
    for release in releases:
        tag = str(release["tag_name"])
        key = _release.version_key(tag)
        if key is None or release["draft"] or (release["prerelease"] and key[3] == 3):
            continue
        body = _release.section(changelog, tag[1:])
        for entry in _release.issues(body, closes=_CLOSES):
            published = datetime.fromisoformat(release["published_at"])
            number = entry["number"]
            fix = Fix(repo, tag[1:], published, number, safe_text(entry["summary"]))
            if number not in best or fix.rank > best[number].rank:
                best[number] = fix
    return list(best.values())


def decide(
    fix: Fix,
    issue: dict[str, Any],
    comments: list[dict[str, Any]],
    events: list[dict[str, Any]],
    now: datetime,
) -> tuple[str, str]:
    """``(action, reason)``. The action is ``skip``, ``comment`` or ``close``."""
    stable = fix.rank[0]
    is_open = issue["state"] == "open"
    if issue.get("pull_request"):
        return "skip", "is a pull request"
    for comment in comments:
        # Only the bot writes a marker that counts, and it is the start of the comment.
        marker = _MARKER.match(comment["body"] or "")
        if (
            marker
            and (comment["user"] or {}).get("login") == BOT
            and marker[1] == fix.repo
            and rank(marker[2]) >= fix.rank
        ):
            return "skip", f"already notified about {marker[2]}"
    if not is_open and now - fix.published > MAX_AGE:
        return "skip", "closed, and the version is old"
    if not is_open and not stable:
        return "skip", "closed, and the version is a beta"
    reopened = [
        datetime.fromisoformat(event["created_at"])
        for event in events
        if event["event"] == "reopened"
    ]
    if reopened and max(reopened) > fix.published:
        return "skip", "opened again after this version"
    if stable and is_open and not reopened:
        return "close", "comment and close"
    return "comment", "comment only"


def comment_body(fix: Fix, action: str) -> str:
    """The comment for *fix*, from the template of ``notify-issues``."""
    return str(
        _release.render_comment(
            {"number": fix.number, "summary": fix.summary},
            fix.version,
            not fix.rank[0],
            f"https://github.com/{OWNER}/{fix.repo}/releases/tag/v{fix.version}",
            name=COMPANIONS[fix.repo],
            marker=f"<!-- home-keeper-companion-release {fix.repo} v{fix.version} -->",
            closes=action == "close",
        )
    )


def api(path: str, *args: str, payload: dict[str, str] | None = None) -> str:
    """The reply of 1 ``gh api`` call. A failed call raises CalledProcessError."""
    command = ["gh", "api", path, *args]
    if payload is not None:
        command += ["--input", "-"]
    text = json.dumps(payload) if payload is not None else None
    return subprocess.run(
        command, input=text, check=True, stdout=subprocess.PIPE, text=True, timeout=60
    ).stdout


def pages(path: str) -> list[dict[str, Any]]:
    """Each item of a list endpoint."""
    items: list[dict[str, Any]] = []
    page = 1
    while batch := json.loads(api(f"{path}?per_page=100&page={page}")):
        items += batch
        page += 1
    return items


def run(post: bool, now: datetime) -> tuple[list[str], bool]:
    """Do or print the plan. Returns the report lines and True if all went well."""
    lines: list[str] = []
    fixes: list[Fix] = []
    ok = True
    for repo in COMPANIONS:
        try:
            releases = pages(f"repos/{OWNER}/{repo}/releases")
            raw = "Accept: application/vnd.github.raw+json"
            changelog = api(f"repos/{OWNER}/{repo}/contents/CHANGELOG.md", "-H", raw)
            fixes += find_fixes(repo, releases, changelog)
        except (subprocess.SubprocessError, ValueError) as error:
            ok = False
            lines.append(f"- {repo}: FAILED, could not read it: {error}")
    done = 0
    for fix in sorted(fixes, key=lambda item: (item.published, item.number)):
        where = f"- #{fix.number} ({fix.repo} v{fix.version})"
        issue_path = f"repos/{HOME}/issues/{fix.number}"
        if done >= MAX_ISSUES:
            lines.append(f"{where}: waits for the next run, the limit is {MAX_ISSUES}")
            continue
        action = "skip"
        try:
            issue = json.loads(api(issue_path))
            comments = pages(f"{issue_path}/comments")
            events = pages(f"{issue_path}/events")
            action, reason = decide(fix, issue, comments, events, now)
            if action == "skip":
                lines.append(f"{where}: skipped, {reason}")
                continue
            done += 1
            body = comment_body(fix, action)
            if not post:
                lines += [f"{where}: would {reason}", "", "~~~~markdown", body, "~~~~"]
                continue
            api(f"{issue_path}/comments", payload={"body": body})
        except (subprocess.SubprocessError, ValueError) as error:
            # No marker is on the issue, so the next run tries again.
            lines.append(f"{where}: FAILED: {error}")
            continue
        try:
            if action == "close":
                closed = {"state": "closed", "state_reason": "completed"}
                api(issue_path, "-X", "PATCH", payload=closed)
            lines.append(f"{where}: {reason}, done")
        except subprocess.SubprocessError as error:
            # The marker stops a second try, so a person must close this issue.
            ok = False
            lines.append(f"{where}: FAILED to close, close it by hand: {error}")
    return lines or ["No companion release names a Home Keeper issue."], ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--post", action="store_true", help="comment and close")
    args = parser.parse_args(argv)
    lines, ok = run(args.post, datetime.now(UTC))
    title = "Companion issue notices" + ("" if args.post else " (dry run)")
    report = "\n".join([f"### {title}", "", *lines, ""])
    print(report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write(report)
    if any("FAILED" in line.split("~~~~")[0] for line in lines):
        print(
            "::warning::A step of the companion issue notices failed. Read the summary."
        )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
