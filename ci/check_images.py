#!/usr/bin/env python3
"""Check the guide images against docs/image-manifest.json.

The manifest maps each image that a guide page shows to the capture that makes it.
This script reads the manifest, the Markdown pages and the capture files. It does
not start Home Assistant, so a typo fails in seconds.

Usage:
  python3 ci/check_images.py                      # the static checks (docs-audit)
  python3 ci/check_images.py --produced DIR       # also: DIR holds each guide image
  python3 ci/check_images.py --list-captures      # the captures that make guide images
  python3 ci/check_images.py --list-captures --shard 2/3

The script uses only the standard library, and every path in it comes from the
manifest, so another repository can copy it with its own manifest.

Manifest format (version 1):
  {
    "version": 1,
    "pages": ["README.md", "docs/guide/**/*.md"],   # globs of the pages to read
    "images_dir": "docs/images",                     # where committed images are
    "site_prefixes": ["/img/screenshots/"],          # URL prefixes of a guide image
    "captures_dir": "tests/e2e",                     # holds <capture>.capture.ts
    "commit_guide_images": false,                    # true: guide PNGs stay committed
    "images": {
      "<file>.png": {"kind": "guide", "capture": "<capture>"},
      "<file>.png": {"kind": "evidence"},            # PR evidence, never in a page
      "<file>.png": {"kind": "asset"}                # committed by hand (brand art)
    }
  }
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

KINDS = ("guide", "evidence", "asset")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")

# `![alt](target "title")` and `<img ... src="target" ...>`.
MD_IMAGE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HTML_IMAGE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
FENCE = re.compile(r"^\s*(```|~~~)")

# docShot(page, 'name' ...) or docShot(page, cond ? 'a' : 'b' ...).
LIT = r"'([a-z0-9][a-z0-9-]*)'"
DOCSHOT = re.compile(r"\bdocShot\(\s*[\w.]+\s*,\s*")
DOCSHOT_ARG = re.compile(rf"(?:{LIT}|[\w.!() ]+\?\s*{LIT}\s*:\s*{LIT})\s*[,)]")
RAW_SHOT = re.compile(r"\.screenshot\(")


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)

    def error(
        self, msg: str, where: str | None = None, line: int | None = None
    ) -> None:
        loc = ""
        if where:
            loc = f"file={where}" + (f",line={line}" if line else "")
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::error {loc}::{msg}")
        prefix = (
            f"{where}:{line}: " if where and line else (f"{where}: " if where else "")
        )
        self.errors.append(prefix + msg)


@dataclass
class Ref:
    page: str
    line: int
    target: str
    name: str | None  # file name under images_dir, or None when it is not an image


def load_manifest(root: Path, path: str, rep: Report) -> dict:
    try:
        data = json.loads((root / path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        rep.error(f"cannot read the manifest: {exc}", path)
        return {}
    if data.get("version") != 1:
        rep.error("the manifest version must be 1", path)
    for name, entry in sorted(data.get("images", {}).items()):
        kind = entry.get("kind")
        if kind not in KINDS:
            rep.error(f"{name}: kind must be one of {', '.join(KINDS)}", path)
        if kind == "guide" and not entry.get("capture"):
            rep.error(f"{name}: a guide image needs a capture", path)
        if kind != "guide" and "capture" in entry:
            rep.error(f"{name}: only a guide image names a capture", path)
    return data


def page_files(root: Path, patterns: list[str]) -> list[str]:
    out: set[str] = set()
    for pat in patterns:
        for hit in glob.glob(str(root / pat), recursive=True):
            out.add(os.path.relpath(hit, root))
    return sorted(out)


def find_refs(root: Path, page: str, manifest: dict) -> list[Ref]:
    images_dir = os.path.normpath(manifest.get("images_dir", "docs/images"))
    prefixes = manifest.get("site_prefixes", [])
    refs: list[Ref] = []
    in_fence = False
    text = (root / page).read_text(encoding="utf-8")
    for n, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for rx in (MD_IMAGE, HTML_IMAGE):
            for m in rx.finditer(line):
                target = m.group(1).split("#")[0].split("?")[0]
                refs.append(
                    Ref(page, n, target, resolve(page, target, images_dir, prefixes))
                )
    return refs


def resolve(page: str, target: str, images_dir: str, prefixes: list[str]) -> str | None:
    """Return the name of a guide image, '' for a bad local path, None for others."""
    for prefix in prefixes:
        if target.startswith(prefix):
            name = target[len(prefix) :]
            # A name with a directory part (`../x.png`) is not under the site prefix.
            return "" if "/" in name else name
    if re.match(r"^[a-z]+:", target) or target.startswith("//"):
        return None  # an external image, such as a badge
    if not target.lower().endswith(IMAGE_EXT):
        return None
    full = os.path.normpath(os.path.join(os.path.dirname(page), target))
    if os.path.dirname(full) != images_dir:
        return ""
    return os.path.basename(full)


def capture_shots(root: Path, manifest: dict, rep: Report) -> dict[str, dict[str, int]]:
    """Map each capture name to the docShot names in it, and check each call site."""
    cdir = manifest.get("captures_dir", "tests/e2e")
    shots: dict[str, dict[str, int]] = {}
    for path in sorted((root / cdir).glob("*.capture.ts")):
        rel = os.path.relpath(path, root)
        cap = path.name[: -len(".capture.ts")]
        names: dict[str, int] = {}
        text = path.read_text(encoding="utf-8")
        for m in RAW_SHOT.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            rep.error("write each screenshot with docShot() from shots.ts", rel, line)
        for m in DOCSHOT.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            arg = DOCSHOT_ARG.match(text, m.end())
            if not arg:
                rep.error(
                    "give docShot a string literal name (or a ternary of 2)", rel, line
                )
                continue
            for name in filter(None, arg.groups()):
                names.setdefault(name, line)
        shots[cap] = names
    return shots


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def committed_images(root: Path, images_dir: str) -> list[str]:
    """The images in *images_dir* that git tracks, or all of them outside a checkout.

    Git answers only when *root* is the top of its work tree. The mutation gate runs
    the tests in a copy under ``mutants/``, which git ignores, so there ``ls-files``
    lists nothing and every image would read as not committed.
    """
    try:
        top = Path(_git(root, "rev-parse", "--show-toplevel").strip())
        if top.resolve() != root.resolve():
            raise ValueError(f"{root} is not the top of its git work tree")
        out = _git(root, "ls-files", "--", images_dir)
        files = [os.path.relpath(p, images_dir) for p in out.splitlines()]
    except (OSError, ValueError, subprocess.CalledProcessError):
        base = root / images_dir
        files = [str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()]
    return sorted(f for f in files if f.lower().endswith(IMAGE_EXT))


def check(root: Path, manifest_path: str, produced: str | None, rep: Report) -> dict:
    manifest = load_manifest(root, manifest_path, rep)
    if not manifest:
        return manifest
    images: dict[str, dict] = manifest.get("images", {})
    images_dir = os.path.normpath(manifest.get("images_dir", "docs/images"))
    guide = {n for n, e in images.items() if e.get("kind") == "guide"}

    # 1. Each image in a page is a guide image (or a committed asset) in the manifest.
    used: set[str] = set()
    for page in page_files(root, manifest.get("pages", [])):
        for ref in find_refs(root, page, manifest):
            if ref.name is None:
                continue
            if ref.name == "":
                rep.error(
                    f"image path {ref.target} does not resolve to {images_dir}/",
                    ref.page,
                    ref.line,
                )
                continue
            entry = images.get(ref.name)
            if entry is None:
                rep.error(f"{ref.name} is not in {manifest_path}", ref.page, ref.line)
            elif entry.get("kind") == "evidence":
                rep.error(
                    f"{ref.name} is PR evidence; a page cannot show it",
                    ref.page,
                    ref.line,
                )
            used.add(ref.name)

    # 2. Each guide image is in a page.
    for name in sorted(guide - used):
        rep.error(
            f"guide image {name} is in no page; remove it or show it", manifest_path
        )

    # 3. Each guide image has 1 producer, and the producer has a docShot of that name.
    shots = capture_shots(root, manifest, rep)
    owners: dict[str, list[str]] = {}
    for cap, names in shots.items():
        for name in names:
            owners.setdefault(f"{name}.png", []).append(cap)
    for name in sorted(guide):
        cap = images[name]["capture"]
        if cap not in shots:
            rep.error(f"{name}: capture {cap}.capture.ts does not exist", manifest_path)
        elif name[: -len(".png")] not in shots[cap]:
            rep.error(
                f"{name}: {cap}.capture.ts has no docShot of that name", manifest_path
            )
        if len(owners.get(name, [])) > 1:
            rep.error(
                f"{name}: more than 1 capture makes it: {owners[name]}", manifest_path
            )

    # 4. Committed images: each one is in the manifest, and guide images are committed
    #    only while `commit_guide_images` is true.
    keep_guide = bool(manifest.get("commit_guide_images", False))
    committed = set(committed_images(root, images_dir))
    for name in sorted(committed):
        entry = images.get(name)
        if entry is None:
            rep.error(f"committed image {name} is not in {manifest_path}", images_dir)
        elif entry.get("kind") == "guide" and not keep_guide:
            rep.error(
                f"{name} is a guide image; the docs build makes it, so delete it",
                images_dir,
            )
    for name, entry in sorted(images.items()):
        if entry.get("kind") in ("evidence", "asset") and name not in committed:
            rep.error(f"{name} ({entry['kind']}) is not committed", manifest_path)
        if entry.get("kind") == "guide" and keep_guide and name not in committed:
            rep.error(
                f"{name} is not committed, but commit_guide_images is true",
                manifest_path,
            )

    # 5. After the captures: each guide image is in the output.
    if produced is not None:
        for name in sorted(guide):
            if not (Path(produced) / name).is_file():
                cap = images[name]["capture"]
                rep.error(
                    f"the docs build did not make {name} (capture {cap})", manifest_path
                )
    return manifest


def guide_captures(manifest: dict) -> list[str]:
    return sorted(
        {
            e["capture"]
            for e in manifest.get("images", {}).values()
            if e.get("kind") == "guide"
        }
    )


def shard(root: Path, manifest: dict, caps: list[str], n: int) -> list[list[str]]:
    """Split the captures into n shards of about the same run time.

    The weight of a capture is its count of docShot calls, which follows its run time
    well enough. The heaviest capture goes to the lightest shard first.
    """
    shots = capture_shots(root, manifest, Report())
    weight = {c: max(1, len(shots.get(c, {}))) for c in caps}
    bins: list[list[str]] = [[] for _ in range(n)]
    load = [0] * n
    for cap in sorted(caps, key=lambda c: (-weight[c], c)):
        k = load.index(min(load))
        bins[k].append(cap)
        load[k] += weight[cap]
    return [sorted(b) for b in bins]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="repository root")
    ap.add_argument("--manifest", default="docs/image-manifest.json")
    ap.add_argument("--produced", help="directory that the captures wrote")
    ap.add_argument("--list-captures", action="store_true")
    ap.add_argument(
        "--shard", help="I/N: print only shard I of N (with --list-captures)"
    )
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    rep = Report()

    if args.list_captures:
        manifest = load_manifest(root, args.manifest, rep)
        caps = guide_captures(manifest)
        if args.shard:
            i, n = (int(x) for x in args.shard.split("/"))
            if not 1 <= i <= n:
                rep.error(f"bad shard {args.shard}")
            caps = shard(root, manifest, caps, n)[i - 1] if 1 <= i <= n else []
        if rep.errors:
            print("\n".join(rep.errors), file=sys.stderr)
            return 1
        print("\n".join(caps))
        return 0

    check(root, args.manifest, args.produced, rep)
    if rep.errors:
        print(f"check_images: {len(rep.errors)} error(s)", file=sys.stderr)
        for e in rep.errors:
            print(f"  {e}", file=sys.stderr)
        return 1
    print("check_images: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
