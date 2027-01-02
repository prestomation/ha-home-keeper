"""The reader of a PDF, as the separate process that Home Assistant starts."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any

import pytest
from pdf_files import ANLEITUNG, MANUAL, pdf

pypdf = pytest.importorskip("pypdf")

_READER = (
    Path(__file__).resolve().parents[2] / "custom_components/home_keeper/pdf_text.py"
)
_LIBRARY = str(Path(pypdf.__file__).parent.parent)


def _process(
    tmp_path: Path, data: bytes, limits: str = ""
) -> subprocess.CompletedProcess[bytes]:
    """The process after its end."""
    file = tmp_path / "file.pdf"
    file.write_bytes(data)
    command = [str(_READER)]
    if limits:
        start = f"import sys, runpy; sys.argv = ['r', *sys.argv[1:]]\n{limits}"
        command = ["-c", start]
    return subprocess.run(
        [sys.executable, "-I", *command, str(file), _LIBRARY],
        capture_output=True,
        timeout=100,
        check=False,
    )


def _run(tmp_path: Path, data: bytes, limits: str = "") -> Any:
    """The result of the process, or None if a limit stopped it."""
    done = _process(tmp_path, data, limits)
    return json.loads(done.stdout) if done.stdout else None


def test_the_text_of_each_page(tmp_path: Path) -> None:
    result = _run(tmp_path, MANUAL)
    assert set(result) == {"pages", "total_pages"}
    assert result["total_pages"] == 4
    assert [page.splitlines()[0] for page in result["pages"]] == [
        "Dishwasher DW 500",
        "Clean the filter",
        "Error codes",
        "Salt",
    ]
    assert "E15 The water protection is active." in result["pages"][2]


def test_german_letters(tmp_path: Path) -> None:
    assert "Öffnen Sie die Klappe" in _run(tmp_path, ANLEITUNG)["pages"][1]


def test_half_of_a_character_does_not_go_out(tmp_path: Path) -> None:
    """A font can map a glyph to a lone surrogate, which no JSON writer accepts."""
    plain = tmp_path / "plain.pdf"
    plain.write_bytes(pdf([["pump X error"]]))
    writer = pypdf.PdfWriter(clone_from=str(plain))
    font = writer.pages[0]["/Resources"]["/Font"]["/F1"]
    table = pypdf.generic.StreamObject()
    table.set_data(
        b"1 begincodespacerange <00> <FF> endcodespacerange\n"
        b"1 beginbfchar <58> <D800> endbfchar"
    )
    font[pypdf.generic.NameObject("/ToUnicode")] = writer._add_object(table)
    writer.write(str(tmp_path / "font.pdf"))
    (page,) = _run(tmp_path, (tmp_path / "font.pdf").read_bytes())["pages"]
    assert "pump ? error" in page


def test_a_missing_library_is_not_a_bad_file(tmp_path: Path) -> None:
    file = tmp_path / "file.pdf"
    file.write_bytes(MANUAL)
    done = subprocess.run(
        [sys.executable, "-I", "-S", str(_READER), str(file), str(tmp_path / "gone")],
        capture_output=True,
        check=False,
    )
    assert json.loads(done.stdout) == {"error": "no_reader"}


def test_a_page_with_no_text_is_empty(tmp_path: Path) -> None:
    assert _run(tmp_path, pdf([[], []])) == {"pages": ["", ""], "total_pages": 2}


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_a_file_that_only_its_owner_can_change(tmp_path: Path, algorithm: str) -> None:
    """Many manuals have an owner password. They open with no password."""
    if algorithm != "RC4-128":
        pytest.importorskip("cryptography")
    _encrypt(tmp_path / "e.pdf", "", algorithm)
    assert len(_run(tmp_path, (tmp_path / "e.pdf").read_bytes())["pages"]) == 4


def test_a_file_with_a_password(tmp_path: Path) -> None:
    _encrypt(tmp_path / "e.pdf", "secret", "RC4-128")
    data = (tmp_path / "e.pdf").read_bytes()
    assert _run(tmp_path, data) == {"error": "unreadable"}


def _encrypt(path: Path, password: str, algorithm: str) -> None:
    plain = path.with_suffix(".plain")
    plain.write_bytes(MANUAL)
    writer = pypdf.PdfWriter(clone_from=str(plain))
    writer.encrypt(password, owner_password="owner", algorithm=algorithm)
    writer.write(str(path))


@pytest.mark.parametrize(
    "data",
    [b"", b"%PDF-1.4\n", b"%PDF-1.4\n" + b"\x00\xff<<" * 900, MANUAL[:400]],
    ids=["empty", "header", "noise", "cut"],
)
def test_a_damaged_file_gives_a_result(tmp_path: Path, data: bytes) -> None:
    result = _run(tmp_path, data)
    assert result == {"error": "unreadable"} or not any(result["pages"])


def test_a_page_list_that_contains_itself(tmp_path: Path) -> None:
    result = _run(tmp_path, pdf([["a"]], kids="2 0 R 4 0 R"))
    assert result is None or "error" in result or len(result["pages"]) <= 600


def test_a_bomb_does_not_fill_the_memory(tmp_path: Path) -> None:
    """20 KB that become 400 MB of page content, 3 layers deep."""
    packer = zlib.compressobj(9)
    block = b"(boom) Tj " * 100_000
    data = b"".join(packer.compress(block) for _ in range(400)) + packer.flush()
    result = _run(tmp_path, pdf([["x"]], content=data))
    assert result is None or "error" in result or result["pages"] == [""]


def test_the_limit_on_cpu_time_stops_the_process(tmp_path: Path) -> None:
    limits = (
        f"sys.path.insert(0, {str(_READER.parent)!r})\n"
        "import pdf_text\n"
        "pdf_text.MAX_CPU_SECONDS = 1\n"
        "def endless(path):\n    while True: pass\n"
        "pdf_text.read_pages = endless\n"
        "pdf_text.main(*sys.argv[1:])"
    )
    done = _process(tmp_path, MANUAL, limits)
    assert done.stdout == b""
    # document_text.py keeps the result for this signal only.
    assert done.returncode == -signal.SIGXCPU


@pytest.mark.parametrize("error", ["ValueError", "OSError"])
def test_a_system_that_refuses_a_limit_still_reads(tmp_path: Path, error: str) -> None:
    """macOS refuses the limit on memory. The limit on CPU time must stay."""
    limits = (
        f"sys.path.insert(0, {str(_READER.parent)!r})\n"
        "import pdf_text, resource\n"
        "real = resource.setrlimit\n"
        "def refuse(kind, limits):\n"
        f"    if kind == resource.RLIMIT_AS: raise {error}\n"
        "    real(kind, limits)\n"
        "resource.setrlimit = refuse\n"
        "pdf_text.main(*sys.argv[1:])\n"
        "assert resource.getrlimit(resource.RLIMIT_CPU)[0] == pdf_text.MAX_CPU_SECONDS"
    )
    done = _process(tmp_path, MANUAL, limits)
    result = json.loads(done.stdout)
    assert (result["total_pages"], result["refused_limits"]) == (4, ["memory"])
    assert done.returncode == 0


def test_the_limits_of_pages_and_characters(tmp_path: Path) -> None:
    limits = (
        f"sys.path.insert(0, {str(_READER.parent)!r})\n"
        "import pdf_text\n"
        "pdf_text.{} = {}\n"
        "pdf_text.main(*sys.argv[1:])"
    )
    result = _run(tmp_path, MANUAL, limits.format("MAX_PAGES", 2))
    assert (len(result["pages"]), result["total_pages"]) == (2, 4)
    result = _run(tmp_path, MANUAL, limits.format("MAX_CHARS", 20))
    assert (sum(map(len, result["pages"])), result["total_pages"]) == (20, 4)
