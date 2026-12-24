"""``ci/publish-gh-pages.sh`` publishes to gh-pages, or fails red.

Each test runs the script against a real Git server on this computer
(``gh_pages_server.py``), which rejects or fails a push on demand. The deploy action
that the script replaced reported an HTTP 500 on a push as a success.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "ci" / "publish-gh-pages.sh"
SERVER = Path(__file__).with_name("gh_pages_server.py")
TOKEN = "secret-token-1234"

#: The branch at the start of each test.
SEED = {
    "index.html": "old",
    "assets/old.js": "old",
    ".nojekyll": "",
    "next/index.html": "next",
    "pr-preview/pr-1/index.html": "one",
    "pr-preview/pr-12/index.html": "twelve",
    "pr-preview-media/pr-1/walkthrough.gif": "gif",
}

ENV = {
    k: v
    for k, v in os.environ.items()
    if not k.startswith(("GIT_", "GITHUB_", "PUBLISH_")) and "proxy" not in k.lower()
} | {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_AUTHOR_NAME": "seed",
    "GIT_AUTHOR_EMAIL": "seed@example.com",
    "GIT_COMMITTER_NAME": "seed",
    "GIT_COMMITTER_EMAIL": "seed@example.com",
}


class Pages:
    """The server, its gh-pages branch and a way to run the script."""

    def __init__(self, root: Path, port: int) -> None:
        self.root = root
        self.repo = root / "owner" / "repo.git"
        self.env = ENV | {
            "GITHUB_SERVER_URL": f"http://127.0.0.1:{port}",
            "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_ACTOR": "someone",
            "GITHUB_ACTIONS": "true",
            "GITHUB_TOKEN": TOKEN,
            "PUBLISH_PAUSE": "0",
            "PUBLISH_TIME_LIMIT": "60",
        }

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            env=ENV,
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def files(self) -> dict[str, str]:
        out = self.git("ls-tree", "-r", "-z", "--name-only", "gh-pages")
        names = out.split("\0")[:-1]
        return {n: self.git("show", f"gh-pages:{n}") for n in names}

    def count(self) -> int:
        return int(self.git("rev-list", "--count", "gh-pages"))

    def plan(self, words: str) -> None:
        (self.root / "plan").write_text(words)

    def pushes(self) -> list[str]:
        log = self.root / "pushes"
        return log.read_text().split() if log.exists() else []

    def start(self, *args: str, **env: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            ["bash", str(SCRIPT), *args],
            env=self.env | env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def run(self, *args: str, **env: str) -> tuple[int, str]:
        process = self.start(*args, **env)
        out, _ = process.communicate(timeout=90)
        return process.returncode, out


def _write(folder: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return str(folder)


@pytest.fixture
def pages(tmp_path: Path) -> Iterator[Pages]:
    root = tmp_path / "server"
    repo = root / "owner" / "repo.git"
    subprocess.run(["git", "init", "-q", "--bare", str(repo)], env=ENV, check=True)
    with subprocess.Popen(
        [sys.executable, str(SERVER), str(root)],
        env=ENV,
        stdout=subprocess.PIPE,
        text=True,
    ) as server:
        try:
            assert server.stdout
            pages = Pages(root, int(server.stdout.readline()))
            pages.git("config", "http.receivepack", "true")
            pages.git("config", "uploadpack.allowFilter", "true")
            seed = _write(tmp_path / "seed", SEED)
            pages.git(f"--work-tree={seed}", "add", "-A", seed)
            commit = pages.git(
                "commit-tree", pages.git("write-tree").strip(), "-m", "0"
            )
            pages.git("update-ref", "refs/heads/gh-pages", commit.strip())
            yield pages
        finally:
            server.terminate()


@pytest.fixture
def site(tmp_path: Path) -> str:
    return _write(tmp_path / "site", {"index.html": "new", "a b/ü.js": "js"})


def _preview(number: int, site: str) -> list[str]:
    target = f"pr-preview/pr-{number}"
    return ["--target", target, "--folder", site, "--message", f"Deploy {number} 🚀"]


def test_a_preview_replaces_only_its_own_folder(pages: Pages, site: str) -> None:
    code, out = pages.run(*_preview(1, site))
    assert code == 0, out
    # The old files of pr-1 are gone, and pr-12 has a name that starts the same.
    kept = {k: v for k, v in SEED.items() if not k.startswith("pr-preview/pr-1/")}
    assert pages.files() == kept | {
        "pr-preview/pr-1/index.html": "new",
        "pr-preview/pr-1/a b/ü.js": "js",
    }
    assert pages.git("log", "-1", "--format=%an|%ae|%cn|%s", "gh-pages").strip() == (
        "someone|someone@users.noreply.github.com|someone|Deploy 1 🚀"
    )
    assert pages.count() == 2


def test_the_root_deploy_keeps_the_named_folders(pages: Pages, site: str) -> None:
    keep = [
        a for n in ("pr-preview", "pr-preview-media", "next") for a in ("--keep", n)
    ]
    code, out = pages.run("--root", *keep, "--folder", site, "--message", "Live")
    assert code == 0, out
    kept = {k: v for k, v in SEED.items() if k.startswith(("pr-", "next/"))}
    assert pages.files() == kept | {
        "index.html": "new",
        "a b/ü.js": "js",
        ".nojekyll": "",
    }


def test_the_root_deploy_never_replaces_a_kept_folder(
    pages: Pages, tmp_path: Path
) -> None:
    site = _write(tmp_path / "bad", {"index.html": "new", "next/index.html": "x"})
    args = ("--root", "--keep", "next", "--folder", site, "--message", "Live")
    code, out = pages.run(*args)
    assert code == 1
    assert "must stay" in out
    assert pages.files() == SEED


def test_a_removal_deletes_only_its_own_folder(pages: Pages) -> None:
    code, out = pages.run("--target", "pr-preview/pr-1", "--remove", "--message", "x")
    assert code == 0, out
    assert pages.files() == {
        k: v for k, v in SEED.items() if not k.startswith("pr-preview/pr-1/")
    }


def test_the_last_removal_deletes_the_parent_folder(pages: Pages) -> None:
    target = "pr-preview-media/pr-1"
    code, out = pages.run("--target", target, "--remove", "--message", "x")
    assert code == 0, out
    assert not [name for name in pages.files() if name.startswith("pr-preview-media")]


@pytest.mark.parametrize("target", ["pr-preview/pr-7", "gone/pr-7"])
def test_the_removal_of_a_missing_folder_changes_nothing(
    pages: Pages, target: str
) -> None:
    code, out = pages.run("--target", target, "--remove", "--message", "x")
    assert code == 0, out
    assert "needs no change" in out
    assert (pages.count(), pages.pushes()) == (1, [])


def test_the_same_site_again_makes_no_commit(pages: Pages, site: str) -> None:
    assert pages.run(*_preview(1, site))[0] == 0
    code, out = pages.run(*_preview(1, site))
    assert code == 0, out
    assert "needs no change" in out
    assert pages.count() == 2


def test_the_first_publish_makes_the_branch(pages: Pages, site: str) -> None:
    pages.git("update-ref", "-d", "refs/heads/gh-pages")
    code, out = pages.run(*_preview(1, site))
    assert code == 0, out
    assert pages.count() == 1


def test_publishers_at_the_same_time_all_land(pages: Pages, site: str) -> None:
    jobs = [pages.start(*_preview(n, site)) for n in range(20, 26)]
    jobs.append(
        pages.start("--target", "pr-preview/pr-1", "--remove", "--message", "x")
    )
    outs = [job.communicate(timeout=90)[0] for job in jobs]
    assert [job.returncode for job in jobs] == [0] * 7, "\n".join(outs)
    files = pages.files()
    assert {n for n in range(20, 26) if f"pr-preview/pr-{n}/index.html" in files} == {
        *range(20, 26)
    }
    assert "pr-preview/pr-1/index.html" not in files
    assert files["index.html"] == "old"
    assert pages.count() == 8


def test_a_push_that_loses_is_made_again_on_the_new_tip(
    pages: Pages, site: str
) -> None:
    # The hook lets another commit in while the first push is on its way.
    hook = pages.repo / "hooks" / "pre-receive"
    hook.write_text(
        "#!/bin/sh\nunset GIT_QUARANTINE_PATH GIT_OBJECT_DIRECTORY "
        "GIT_ALTERNATE_OBJECT_DIRECTORIES\n"
        'rm "$0"\nnew=$(git commit-tree gh-pages^{tree} -p gh-pages -m other)\n'
        "git update-ref refs/heads/gh-pages $new\n"
    )
    hook.chmod(0o755)
    code, out = pages.run(*_preview(1, site))
    assert code == 0, out
    assert "Another push got in first" in out
    subjects = pages.git("log", "--format=%s", "gh-pages").splitlines()
    assert subjects == ["Deploy 1 🚀", "other", "0"]


def test_a_push_goes_through_after_two_server_errors(pages: Pages, site: str) -> None:
    pages.plan("500 500 ok")
    code, out = pages.run(*_preview(1, site))
    assert code == 0, out
    assert pages.pushes() == ["500", "500", "ok"]
    assert pages.files()["pr-preview/pr-1/index.html"] == "new"
    assert pages.count() == 2


def test_a_server_that_always_fails_makes_the_job_red(pages: Pages, site: str) -> None:
    pages.plan("500*")
    code, out = pages.run(*_preview(1, site), PUBLISH_TIME_LIMIT="2")
    assert code == 1
    assert "::error::gh-pages: the publish failed." in out
    assert "Published" not in out
    assert len(pages.pushes()) > 1
    assert pages.files() == SEED


def test_a_push_that_landed_with_an_error_is_not_made_again(
    pages: Pages, site: str
) -> None:
    pages.plan("landed ok")
    code, out = pages.run(*_preview(1, site))
    assert code == 0, out
    assert "The branch contains commit" in out
    assert pages.pushes() == ["landed"]
    assert pages.count() == 2


def test_an_error_that_stays_fails_at_once(pages: Pages, site: str) -> None:
    pages.plan("403*")
    code, out = pages.run(*_preview(1, site))
    assert code == 1
    assert "another try cannot help" in out
    assert pages.pushes() == ["403"]


def test_the_token_is_sent_but_never_printed(pages: Pages, site: str) -> None:
    code, out = pages.run(*_preview(1, site), GIT_TRACE_CURL="1", GIT_CURL_VERBOSE="1")
    assert code == 0, out
    basic = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    sent = (pages.root / "headers").read_text().splitlines()
    assert set(sent) == {f"basic {basic}"}
    assert TOKEN not in out
    # Only the command that tells the runner to mask it.
    assert [ln for ln in out.splitlines() if basic in ln] == [f"::add-mask::{basic}"]


@pytest.mark.parametrize(
    "target",
    ["", ".", "..", "/", "/etc", "a/", "a//b", "../x", "a/../b", "a/.", ".git", "a b"],
)
def test_an_unsafe_target_is_refused(pages: Pages, site: str, target: str) -> None:
    code, out = pages.run("--target", target, "--folder", site, "--message", "x")
    assert code == 1
    assert "is not a plain folder name" in out
    assert not (pages.root / "headers").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--folder", "SITE", "--message", "x"],
        ["--root", "--target", "a", "--folder", "SITE", "--message", "x"],
        ["--root", "--remove", "--message", "x"],
        ["--root", "--keep", "../x", "--folder", "SITE", "--message", "x"],
        ["--target", "a", "--keep", "b", "--folder", "SITE", "--message", "x"],
        ["--target", "a", "--folder", "SITE"],
        ["--target", "a", "--folder", "EMPTY", "--message", "x"],
        ["--target", "a", "--folder", "MISSING", "--message", "x"],
        ["--target", "a", "--folder", "SITE", "--remove", "--message", "x"],
        ["--target", "a", "--folder", "SITE", "--message", "x", "--force"],
        ["--target"],
    ],
)
def test_wrong_arguments_are_refused(
    pages: Pages, site: str, tmp_path: Path, args: list[str]
) -> None:
    (tmp_path / "empty").mkdir()
    paths = {"SITE": site, "EMPTY": str(tmp_path / "empty"), "MISSING": "/no/folder"}
    code, out = pages.run(*[paths.get(a, a) for a in args])
    assert code == 1
    assert "::error::gh-pages:" in out
    assert not (pages.root / "headers").exists()


def test_the_site_cannot_run_a_filter_or_add_a_repository(
    pages: Pages, tmp_path: Path
) -> None:
    site = _write(
        tmp_path / "odd",
        {".gitattributes": "* text eol=crlf filter=lfs\n", "a.txt": "a\r\nb\n"},
    )
    code, out = pages.run(*_preview(1, site))
    assert code == 0, out
    assert pages.git("cat-file", "-s", "gh-pages:pr-preview/pr-1/a.txt").strip() == "5"

    subprocess.run(["git", "init", "-q", f"{site}/sub"], env=ENV, check=True)
    subprocess.run(
        ["git", "-C", f"{site}/sub", "commit", "-q", "--allow-empty", "-m", "x"],
        env=ENV,
        check=True,
    )
    code, out = pages.run(*_preview(1, site))
    assert code == 1
    assert "contains a Git repository" in out
