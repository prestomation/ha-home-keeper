"""Read the text of 1 PDF file. ``document_text.py`` runs this file as a program.

A PDF comes from the internet, and a damaged or hostile one can use all memory or never
end. So a separate process reads it, with limits that the operating system enforces.
Home Assistant stays up if this process stops. Keep this file free of imports from Home
Keeper and Home Assistant: the process starts with ``python -I`` and loads only pypdf.

The result is 1 line of JSON on stdout: ``{"pages": [...], "total_pages": 12}``, or
``{"error": "unreadable"}``. No result means that the process stopped, which says
nothing about the file, unless the exit code is that of the limit on CPU time.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any

MAX_MEMORY_BYTES = 512 * 1024 * 1024
MAX_CPU_SECONDS = 60
MAX_PAGES = 600
MAX_CHARS = 1_500_000


def limit_process() -> list[str]:
    """Set the limits of this process, and let Home Assistant go first.

    The result names each limit that the system refuses.
    """
    import resource

    refused = []
    for name, kind, limits in (
        ("memory", resource.RLIMIT_AS, (MAX_MEMORY_BYTES, MAX_MEMORY_BYTES)),
        # The first number gives SIGXCPU, which differs from a stop by the system. The
        # second one gives SIGKILL.
        ("CPU time", resource.RLIMIT_CPU, (MAX_CPU_SECONDS, MAX_CPU_SECONDS + 5)),
        ("core file", resource.RLIMIT_CORE, (0, 0)),
    ):
        # A system can refuse a limit: macOS has none on memory. The others and the
        # timeout of Home Assistant still stop a bad file.
        try:
            resource.setrlimit(kind, limits)
        except (OSError, ValueError):
            refused.append(name)
    os.nice(10)
    with contextlib.suppress(OSError):
        # If the computer has no memory left, Linux stops this process first.
        Path("/proc/self/oom_score_adj").write_text("1000", "ascii")
    return refused


def read_pages(path: str) -> dict[str, Any]:
    """The text of each page of the PDF at *path*, up to the 2 limits of size."""
    from pypdf import PdfReader

    reader = PdfReader(path)
    total = len(reader.pages)
    pages: list[str] = []
    left = MAX_CHARS
    for number in range(min(total, MAX_PAGES)):
        try:
            text = reader.pages[number].extract_text()
        except MemoryError:
            raise
        except Exception:  # 1 damaged page does not hide the others
            text = ""
        # A damaged font can give half of a character, which is not valid in UTF-8.
        text = text.encode("utf-8", "replace").decode("utf-8")[:left]
        left -= len(text)
        pages.append(text)
        if not left:
            break
    return {"pages": pages, "total_pages": total}


def main(path: str, library: str) -> None:
    """Print the text of the PDF at *path*. *library* is the folder that has pypdf."""
    refused = limit_process()
    if library not in sys.path:
        sys.path.append(library)
    try:
        result = read_pages(path)
    except ImportError:
        result = {"error": "no_reader"}
    except Exception:  # the parser raises many types for a bad file
        result = {"error": "unreadable"}
    if refused:
        result["refused_limits"] = refused
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main(*sys.argv[1:])
