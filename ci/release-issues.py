#!/usr/bin/env python3
"""Extract a CHANGELOG section and the GitHub issues it says it fixes.

``release.yml`` uses this twice. Once to pull the ``## [X.Y.Z]`` section out of
``CHANGELOG.md`` for the GitHub Release body, and once to work out which issues that
release ships a fix for, so ``notify-issues`` can tell each reporter which version
carries it (and close the issue when that version is stable).

That second use is why the parsing is strict. An issue only closes because its number
appeared here, so a false positive closes something that isn't fixed:

* Only ``Fixes|Closes|Resolves #N`` counts. The CHANGELOG also carries softer refs
  like ``(Related to #161)``, which must *not* close anything.
* A bare ``(#N)`` never counts. This repo overloads it — ``(#189)`` in a commit
  subject is the PR number appended by squash-merge, while ``(#183)`` in the same
  subject is the issue. There is no way to tell them apart, so neither is read.

Usage:
    python3 ci/release-issues.py --version 0.16.0 --notes   # the section, verbatim
    python3 ci/release-issues.py --version 0.16.0 --json    # [{number, summary, docs}]
    python3 ci/release-issues.py --version 0.16.0 --comments --release-url URL
    python3 ci/release-issues.py --check-docs [--site-dir website/build]
    git log --format=%B a..b | python3 ci/release-issues.py --scan  # refs, one per line

``--notes`` and ``--json`` exit 1 when the version has no section — a release must
not ship with empty notes, and ``release.yml`` already treated that as fatal.

The ``Docs:`` trailer. Each bullet that fixes an issue carries 1 indented line that
names the guide pages of the change, or says that there are none::

    - **Due dates.** A task shows when it is due. (Fixes #12)
      Docs: docs/guide/tasks/fixed-schedules.md, docs/guide/views/dashboard-card.md

``--json`` and ``--comments`` turn each page into a link to the rendered site.
``--check-docs`` fails a top section where a fixing bullet has no ``Docs:`` line, or
names a page that is not a guide page, not in git, or (with ``--site-dir``) not in
the built site. The trailer is not part of the summary that the comment quotes.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

_REPO = Path(__file__).resolve().parents[1]
_DEFAULT_CHANGELOG = _REPO / "CHANGELOG.md"

# The root of the live docs site. A beta links the prerelease build under ``next/``.
# release.yml passes the root of the repository that runs it, so a fork or a copy of
# this script in another repository gets its own site.
SITE_ROOT = "https://prestomation.github.io/ha-home-keeper/"

# Closing keywords only. ``Related to #N`` and bare ``(#N)`` are deliberately absent —
# see the module docstring.
_CLOSING_WORDS = r"fix(?:es|ed)?|close[sd]?|resolve[sd]?"
_CLOSES = re.compile(rf"\b(?:{_CLOSING_WORDS})\s+#(\d+)\b", re.IGNORECASE)

# ``--scan`` reads commit messages, where the new convention is ``Refs #N`` (the PR
# links the issue without closing it). Anything that mentions an issue at all is worth
# cross-checking against the changelog, so this is the looser pattern.
_MENTIONS = re.compile(rf"\b(?:{_CLOSING_WORDS}|refs?)\s+#(\d+)\b", re.IGNORECASE)

# A bullet at any indent, ordered or unordered. A nested bullet is its own entry, not
# part of its parent's text, so a ``Fixes #N`` inside one is quoted with the bullet
# that actually describes it. An indented line that is *not* a bullet is still a
# continuation. Ordered items count too: dropping them would silently swallow a
# ``Fixes #N`` written as ``1. …`` and leave that issue open forever.
_BULLET = re.compile(r"^\s*(?:[-*]|\d+\.)\s")
_HEADING = re.compile(r"^#")

# A thematic break (``---``, ``* * *``, ``- - -``). ``* * *`` and ``- - -`` otherwise
# read as a bullet whose text is ``* *``, which then swallows the prose beneath it and
# quotes that nonsense back at the reporter.
_HRULE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")

# Both CommonMark fence styles. A ``~~~`` block used to sail straight through, so a
# ``Fixes #N`` in a code sample would close a stranger's issue.
_FENCE = re.compile(r"^\s*(?:`{3,}|~{3,})")

# The ``Docs:`` trailer of a bullet. It is a continuation line, so it can be indented
# or lazy (at column 0), as Markdown allows. Group 1 is the list of pages.
_DOCS_LINE = re.compile(r"^\s*Docs:(.*)$")
_DOCS_NONE = "none"
_GUIDE_PREFIX = "docs/guide/"

# The ``(Thanks @user!)`` credit at the end of a bullet. See ``summarize``.
_CREDIT = re.compile(r"\s*\(Thanks\b[^()]*\)")

# vX.Y.Z with an optional PEP 440 pre-release suffix — the only shapes release.yml
# accepts, and so the only tags this project produces.
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")
_STAGES = {"a": 0, "b": 1, "rc": 2}


def section(changelog: str, version: str) -> str:
    """Return the ``## [version]`` section of *changelog*, heading line included.

    Everything from the heading up to (not including) the next ``## [`` heading, which
    is what the release body has always contained. Returns "" when there is no such
    section.
    """
    heading = f"## [{version}]"
    out: list[str] = []
    found = False
    for line in changelog.splitlines():
        if not found:
            if line.startswith(heading):
                found = True
                out.append(line)
            continue
        if line.startswith("## ["):
            break
        out.append(line)
    if not found:
        return ""
    return "\n".join(out) + "\n"


class Bullet(NamedTuple):
    """1 bullet of a section: where it starts, its text and its ``Docs:`` lines.

    ``line`` is the 1-based line of the bullet in the text that was parsed.
    ``docs`` holds 1 ``(line, value)`` pair for each ``Docs:`` line of the bullet,
    with the value after the colon, stripped.
    """

    line: int
    text: str
    docs: list[tuple[int, str]]


def parse_bullets(text: str) -> list[Bullet]:
    """Split *text* into its Markdown bullets, each flattened to one line.

    A bullet runs from a ``- ``, ``* `` or ``1. `` (at any indent) until the next
    bullet, heading, thematic break or blank line. The changelog wraps prose across
    several indented continuation lines, and a ``Fixes #N`` often lands on a different
    line from the sentence that describes it, so the whole bullet has to be reassembled
    before either can be read.

    Fenced code blocks are dropped, in both ``` and ``~~~`` styles. A ``Fixes #N``
    inside one is a code sample, not a claim that this release fixed anything, and
    acting on it would close a stranger's issue. An unclosed fence therefore swallows
    the rest of the section — the same thing a Markdown renderer does, and the safe
    direction to err in when the alternative is closing an issue by accident. A
    ``Docs:`` line in a fence is dropped in the same way.

    A ``Docs:`` continuation line goes into ``Bullet.docs`` and not into the text.
    """
    out: list[Bullet] = []
    current: list[str] = []
    docs: list[tuple[int, str]] = []
    start = 0
    fenced = False

    def flush() -> None:
        if current:
            joined = re.sub(r"\s+", " ", " ".join(current)).strip()
            out.append(Bullet(start, joined, list(docs)))
        current.clear()
        docs.clear()

    for number, line in enumerate(text.splitlines(), start=1):
        if _FENCE.match(line):
            # Skip the fence itself but keep the bullet open: prose after a code
            # sample belongs to the bullet that introduced it, and closing here would
            # silently drop a `Fixes #N` that follows the sample.
            fenced = not fenced
            continue
        if fenced:
            continue
        if _HRULE.match(line):
            flush()
        elif _BULLET.match(line):
            flush()
            start = number
            current.append(_BULLET.sub("", line))
        elif not line.strip() or _HEADING.match(line):
            flush()
        elif current:
            docs_line = _DOCS_LINE.match(line)
            if docs_line:
                docs.append((number, docs_line.group(1).strip()))
            else:
                current.append(line.strip())
    flush()
    return out


def bullets(text: str) -> list[str]:
    """The text of each bullet of *text*, in order. See ``parse_bullets``."""
    return [bullet.text for bullet in parse_bullets(text)]


def summarize(bullet: str) -> str:
    """The whole bullet, for quoting back at the issue reporter.

    The reporter gets the full changelog entry: the bold lead, what a user notices,
    and any caveat. A bullet is at most three sentences, so it fits in a comment.

    The ``(Thanks @user!)`` credit is removed. It is for the CHANGELOG, and an
    ``@`` mention in a comment would notify the contributor on every release.
    """
    return _CREDIT.sub("", bullet).strip()


def guide_route(path: str) -> str | None:
    """The site route of the guide page *path*, or None if *path* is not one.

    ``website/scripts/doc-map.mjs`` authors each page at
    ``docs/guide/<group>/<slug>.md`` and serves it at ``/docs/guide/<slug>``: the
    group directory only sets the sidebar category. ``sync-docs.mjs`` drops the
    front matter of the source, so a page cannot set its own slug, and an
    ``index.md`` is served at ``/docs/guide/index``. ``--check-docs --site-dir``
    proves each route against the built site, so a change to ``guideRoute`` fails CI.
    """
    if path_problem(path) is not None:
        return None
    slug = path[len(_GUIDE_PREFIX) :].split("/")[1][: -len(".md")]
    return f"/docs/guide/{slug}"


def path_problem(path: str) -> str | None:
    """Why *path* cannot be a guide page in a ``Docs:`` line, or None if it can."""
    if not path:
        return "an empty page name"
    if "\\" in path or path.startswith("/"):
        return f"'{path}' is not a relative POSIX path"
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return f"'{path}' has an empty, '.' or '..' part"
    if not path.startswith(_GUIDE_PREFIX):
        return f"'{path}' is not under {_GUIDE_PREFIX}"
    if len(parts) != 4 or not parts[3].endswith(".md") or parts[3] == ".md":
        return f"'{path}' is not a page {_GUIDE_PREFIX}<group>/<page>.md"
    return None


def docs_pages(value: str) -> tuple[list[str], list[str]]:
    """Read the value of 1 ``Docs:`` line: ``(pages, problems)``.

    ``none`` alone gives no page. ``none`` with a page, an empty item, or a page
    that is not a guide page is a problem.
    """
    items = [item.strip() for item in value.split(",")]
    if items == [_DOCS_NONE]:
        return [], []
    problems: list[str] = []
    if _DOCS_NONE in items:
        problems.append("'none' is mixed with a page")
    pages: list[str] = []
    for item in items:
        if item == _DOCS_NONE:
            continue
        problem = path_problem(item)
        if problem is not None:
            problems.append(problem)
        elif item not in pages:
            pages.append(item)
    return pages, problems


def bullet_docs(bullet: Bullet) -> list[str]:
    """The valid guide pages that the ``Docs:`` lines of *bullet* name."""
    pages: list[str] = []
    for _, value in bullet.docs:
        for page in docs_pages(value)[0]:
            if page not in pages:
                pages.append(page)
    return pages


def docs_links(pages: list[str], docs_base: str) -> list[dict[str, str]]:
    """``[{path, url}]`` for each page, on the site at *docs_base*."""
    base = docs_base.rstrip("/")
    links = []
    for page in pages:
        route = guide_route(page)
        if route is not None:
            links.append({"path": page, "url": f"{base}{route}"})
    return links


def issues(
    text: str, docs_base: str = SITE_ROOT, closes: re.Pattern[str] = _CLOSES
) -> list[dict[str, object]]:
    """Issues *text* claims to fix, in first-mention order, deduped.

    A number can legitimately appear in more than one bullet (a fix split across two
    entries), and the stable section repeats the refs from its betas, so dedupe is not
    optional. ``docs`` links the guide pages of the bullet that first names the issue,
    on the site at *docs_base*. A bullet with no valid ``Docs:`` page gives ``[]``:
    at release time a bad trailer must not fail a release that is already published.
    Group 1 of *closes* is the issue number (``ci/companion_issues.py`` passes its own).
    """
    seen: dict[int, dict[str, object]] = {}
    for bullet in parse_bullets(text):
        summary = summarize(bullet.text)
        for match in closes.finditer(bullet.text):
            number = int(match.group(1))
            if number not in seen:
                seen[number] = {
                    "number": number,
                    "summary": summary,
                    "docs": docs_links(bullet_docs(bullet), docs_base),
                }
    return list(seen.values())


def render_comment(
    entry: dict[str, object],
    version: str,
    beta: bool,
    release_url: str,
    titles: dict[str, str] | None = None,
    *,
    name: str = "Home Keeper",
    marker: str | None = None,
    closes: bool = True,
) -> str:
    """The comment that ``notify-issues`` posts on the issue of *entry*.

    The first line is a marker, so a second run of the job posts nothing twice. A
    beta says how to try the fix and leaves the issue open. A stable says that the
    fix shipped. ``titles`` maps a page path to its link text. A page with no title
    shows its path. The docs section is left out when *entry* has no page.

    ``ci/companion_issues.py`` passes the *name* and the *marker* of a companion, and
    ``closes=False`` for a stable that leaves the issue open.
    """
    marker = marker or f"<!-- home-keeper-release v{version} -->"
    summary = str(entry.get("summary") or "")
    quote = f"\n> {summary}\n" if summary else ""
    docs = entry.get("docs") or []
    names = titles or {}
    section_lines = ""
    if docs:
        rows = [
            f"- [{names.get(str(link['path']), str(link['path']))}]({link['url']})"
            for link in docs  # type: ignore[union-attr]
        ]
        section_lines = "\n**Docs for this change:**\n\n" + "\n".join(rows) + "\n"
    notes = f"\n\n[Release notes]({release_url})"
    if beta:
        return (
            f"{marker}\n**Fixed in {name} v{version}**, out now as a beta.\n"
            f"{quote}{section_lines}\n"
            f"To try it before it ships to everyone, open {name} in Home Assistant "
            "Marketplace, turn on **Include pre-releases** in the ⋮ menu and update. "
            f"This issue stays open until the fix reaches a stable release.{notes}"
        )
    ending = (
        "Closing this out. If you still run into it after updating, reopen the issue "
        "or leave a comment and it'll be picked back up."
        if closes
        else "This issue was opened again before, so it stays open. "
        "Close it if the update fixes it for you."
    )
    return (
        f"{marker}\n**Shipped in {name} v{version}.** "
        "Update in Home Assistant Marketplace to get it.\n"
        f"{quote}{section_lines}\n"
        f"{ending}{notes}"
    )


def top_section(changelog: str) -> tuple[str, int, str]:
    """``(version, first line, text)`` of the first ``## [`` section of *changelog*.

    The first line is 1-based, so a line of the text plus it, less 1, is the line in
    the file. Returns ``("", 0, "")`` when the changelog has no section.
    """
    for number, line in enumerate(changelog.splitlines(), start=1):
        match = re.match(r"^## \[([^\]]+)\]", line)
        if match:
            version = match.group(1)
            return version, number, section(changelog, version)
    return "", 0, ""


def built_page(site_dir: Path, route: str) -> bool:
    """True if the built site in *site_dir* has the page that serves *route*."""
    rel = route.lstrip("/")
    return (site_dir / f"{rel}.html").is_file() or (
        site_dir / rel / "index.html"
    ).is_file()


def check_docs(
    changelog: str,
    tracked: set[str],
    site_dir: Path | None = None,
    name: str = "CHANGELOG.md",
) -> list[str]:
    """Problems with the ``Docs:`` trailers of the top section of *changelog*.

    Only a bullet that fixes an issue needs a trailer. Each problem is 1 line that
    names the file and line, the bullet, the problem and the fix. *tracked* is the
    set of paths in git. With *site_dir*, each page must also be in the built site.
    """
    _, first, text = top_section(changelog)
    errors: list[str] = []
    for bullet in parse_bullets(text):
        numbers = sorted({int(m.group(1)) for m in _CLOSES.finditer(bullet.text)})
        if not numbers:
            continue
        refs = ", ".join(f"#{n}" for n in numbers)
        lead = bullet.text if len(bullet.text) <= 60 else bullet.text[:57] + "..."
        where = f"{name}:{first + bullet.line - 1}"
        if not bullet.docs:
            errors.append(
                f"{where}: the bullet '{lead}' fixes {refs} and has no Docs line. "
                "Fix: add an indented line 'Docs: docs/guide/<group>/<page>.md' "
                "or 'Docs: none'."
            )
            continue
        if len(bullet.docs) > 1:
            line = first + bullet.docs[1][0] - 1
            errors.append(
                f"{name}:{line}: the bullet '{lead}' has more than 1 Docs line. "
                "Fix: put all pages on 1 line, separated by commas."
            )
        for docs_line, value in bullet.docs:
            line = first + docs_line - 1
            pages, problems = docs_pages(value)
            for problem in problems:
                errors.append(
                    f"{name}:{line}: the Docs line of '{lead}' is wrong: {problem}. "
                    "Fix: write 'Docs: none', or only paths "
                    "docs/guide/<group>/<page>.md separated by commas."
                )
            for page in pages:
                if page not in tracked:
                    errors.append(
                        f"{name}:{line}: the Docs page '{page}' of '{lead}' is not "
                        "in git. Fix: correct the path, or add the page."
                    )
                    continue
                route = guide_route(page)
                if site_dir is not None and route and not built_page(site_dir, route):
                    errors.append(
                        f"{name}:{line}: the Docs page '{page}' of '{lead}' is not "
                        f"in the built site at {route}. Fix: add the page to "
                        "USER_SECTIONS in website/scripts/doc-map.mjs, or correct "
                        "the path."
                    )
    return errors


def page_titles(pages: list[str], root: Path = _REPO) -> dict[str, str]:
    """The first ``# `` heading of each page in *root*, as its link text."""
    titles: dict[str, str] = {}
    for page in pages:
        try:
            lines = (root / page).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if line.startswith("# "):
                titles[page] = line[2:].strip()
                break
    return titles


def scan(text: str) -> list[int]:
    """Every issue number *text* mentions, deduped, in first-mention order."""
    seen: list[int] = []
    for match in _MENTIONS.finditer(text):
        number = int(match.group(1))
        if number not in seen:
            seen.append(number)
    return seen


def missing(commits: str, section_body: str) -> list[int]:
    """Issues the shipped commits reference but the release notes never mention.

    The one silent failure of shipping-closes-the-issue: forget the ``Fixes #N`` line
    in the changelog and the issue is never notified and never closed — it just sits
    open forever with no signal that anything went wrong. ``release.yml`` turns this
    into a warning (never a failure: the release is already tagged and published by
    the time it runs, and changelog bookkeeping must not look like a broken release).
    """
    listed = {entry["number"] for entry in issues(section_body)}
    return [number for number in scan(commits) if number not in listed]


def version_key(tag: str) -> tuple[int, int, int, int, int] | None:
    """Sort key for a ``vX.Y.Z[{a|b|rc}N]`` tag, or None if it isn't one.

    ``git tag --sort=-v:refname`` cannot do this. Git orders a bare ``v0.16.0``
    *below* every one of its own pre-releases, so asking git for the tag before
    ``v0.17.0b1`` hands back ``v0.16.0rc1`` when ``v0.16.0`` shipped after it. PEP 440
    is the opposite — a final release outranks its pre-releases — which is the order
    this project's tags actually mean.
    """
    match = _TAG.match(tag)
    if not match:
        return None
    major, minor, patch, stage, serial = match.groups()
    # Stage 3 = a final release, which outranks rc > b > a at the same X.Y.Z.
    return (
        int(major),
        int(minor),
        int(patch),
        _STAGES.get(stage, 3) if stage else 3,
        int(serial) if serial else 0,
    )


def previous_tags(tags: list[str], version: str) -> list[str]:
    """Candidate predecessors of *version*, newest first.

    The kind of release decides what may be a predecessor, mirroring how the changelog
    is written (AGENTS.md): a **stable**'s section covers everything since the last
    *stable* — the betas in between are rolled into it — so only bare ``vX.Y.Z`` tags
    qualify. A **beta**'s section covers only its own increment, so the previous tag of
    any kind qualifies; measuring a beta from the last stable makes every earlier
    beta's fixes look like omissions.
    """
    current = version_key(f"v{version}")
    if current is None:
        return []
    stable_only = current[3] == 3

    keyed = []
    for tag in tags:
        key = version_key(tag)
        if key is None or key >= current:
            continue
        if stable_only and key[3] != 3:
            continue
        keyed.append((key, tag))
    return [tag for _, tag in sorted(keyed, reverse=True)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", help="release version, e.g. 0.16.0 or 0.16.0b1")
    parser.add_argument("--changelog", type=Path, default=_DEFAULT_CHANGELOG)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--notes", action="store_true", help="print the section verbatim")
    mode.add_argument("--json", action="store_true", help="print the issues as JSON")
    mode.add_argument(
        "--scan", action="store_true", help="print issue refs read from stdin"
    )
    mode.add_argument(
        "--missing",
        action="store_true",
        help="print, as JSON, the issues stdin references that the section omits",
    )
    mode.add_argument(
        "--previous-tags",
        action="store_true",
        help="rank the tags on stdin as predecessors of --version, newest first",
    )
    mode.add_argument(
        "--comments",
        action="store_true",
        help="print, as JSON, the comment that each issue gets: [{number, body}]",
    )
    mode.add_argument(
        "--check-docs",
        action="store_true",
        help="check the Docs: lines of the top section; exit 1 on a problem",
    )
    parser.add_argument(
        "--docs-base",
        default=SITE_ROOT,
        help="site root that the docs links use (default: the live site)",
    )
    parser.add_argument("--release-url", help="release page that --comments links")
    parser.add_argument(
        "--prerelease",
        choices=["true", "false"],
        help="for --comments: true for a beta comment, false for a stable comment",
    )
    parser.add_argument(
        "--site-dir",
        type=Path,
        help="for --check-docs: the built site, which must hold each page",
    )
    args = parser.parse_args(argv)

    if args.check_docs:
        return _check_docs_main(args.changelog, args.site_dir)

    if args.scan:
        for number in scan(sys.stdin.read()):
            print(number)
        return 0

    if not args.version:
        parser.error("--version is required except with --scan and --check-docs")

    if args.previous_tags:
        for tag in previous_tags(sys.stdin.read().split(), args.version):
            print(tag)
        return 0

    body = section(args.changelog.read_text(encoding="utf-8"), args.version)
    if not body.strip():
        print(
            f"::error::CHANGELOG.md has no '## [{args.version}]' section "
            "(or it is empty).",
            file=sys.stderr,
        )
        return 1

    if args.notes:
        sys.stdout.write(body)
    elif args.comments:
        if not args.release_url or args.prerelease is None:
            parser.error("--comments needs --release-url and --prerelease")
        entries = issues(body, args.docs_base)
        pages = [str(link["path"]) for e in entries for link in e["docs"]]  # type: ignore[attr-defined]
        titles = page_titles(pages)
        out = [
            {
                "number": entry["number"],
                "body": render_comment(
                    entry,
                    args.version,
                    args.prerelease == "true",
                    args.release_url,
                    titles,
                ),
            }
            for entry in entries
        ]
        json.dump(out, sys.stdout)
        sys.stdout.write("\n")
    elif args.missing:
        json.dump(missing(sys.stdin.read(), body), sys.stdout)
        sys.stdout.write("\n")
    else:
        json.dump(issues(body, args.docs_base), sys.stdout)
        sys.stdout.write("\n")
    return 0


def _check_docs_main(changelog: Path, site_dir: Path | None) -> int:
    if site_dir is not None and not site_dir.is_dir():
        print(f"::error::the built site {site_dir} does not exist.", file=sys.stderr)
        return 1
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--", _GUIDE_PREFIX],
        cwd=_REPO,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    tracked = {path for path in listed.split("\0") if path}
    try:
        name = str(changelog.resolve().relative_to(_REPO))
    except ValueError:
        name = str(changelog)
    errors = check_docs(changelog.read_text(encoding="utf-8"), tracked, site_dir, name)
    for error in errors:
        print(f"::error::{error}")
    if errors:
        return 1
    where = f" and in {site_dir}" if site_dir is not None else ""
    print(f"Docs lines of the top section of {name}: OK (pages in git{where}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
