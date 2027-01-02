"""Small PDF files for the tests. Nothing here comes from a real manual."""

from __future__ import annotations

import zlib
from collections.abc import Sequence


def pdf(
    pages: Sequence[Sequence[str]], *, content: bytes | None = None, kids: str = ""
) -> bytes:
    """A PDF with a text line for each string of each page.

    *content* replaces the content of each page, as it is in the file. *kids* replaces
    the list of pages.
    """
    count = len(pages)
    listed = kids or " ".join(f"{4 + 2 * n} 0 R" for n in range(count))
    bodies = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {count} /Kids [{listed}] >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>",
    ]
    for number, lines in enumerate(pages):
        bodies.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {5 + 2 * number} 0 R >>".encode()
        )
        data = content if content is not None else zlib.compress(_content(lines))
        bodies.append(
            f"<< /Length {len(data)} /Filter /FlateDecode >>\nstream\n".encode()
            + data
            + b"\nendstream"
        )
    out = b"%PDF-1.4\n"
    places = []
    for number, body in enumerate(bodies, start=1):
        places.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    table = len(out)
    out += f"xref\n0 {len(bodies) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{place:010d} 00000 n \n".encode() for place in places)
    out += f"trailer << /Size {len(bodies) + 1} /Root 1 0 R >>\n".encode()
    return out + f"startxref\n{table}\n%%EOF\n".encode()


def _content(lines: Sequence[str]) -> bytes:
    shown = b""
    for line in lines:
        text = line.encode("cp1252")
        for char in (b"\\", b"(", b")"):
            text = text.replace(char, b"\\" + char)
        shown += b"(" + text + b") Tj T*\n"
    return b"BT /F1 11 Tf 14 TL 50 790 Td\n" + shown + b"ET"


MANUAL = pdf(
    [
        ["Dishwasher DW 500", "User manual", "Read the safety rules first."],
        [
            "Clean the filter",
            "Clean the filter 1 time each month. Turn the filter to the left and",
            "lift it out. Wash it with warm water and a soft brush.",
        ],
        [
            "Error codes",
            "E15 The water protection is active. Close the water tap and call service.",
            "E24 The drain hose is blocked. Remove the bend from the hose.",
        ],
        ["Salt", "Fill the salt container when the salt light is on."],
    ]
)

ANLEITUNG = pdf(
    [
        ["Waschmaschine WM 7", "Gebrauchsanleitung"],
        [
            "Flusensieb reinigen",
            "Öffnen Sie die Klappe und drehen Sie das Flusensieb heraus. Spülen Sie",
            "das Sieb unter fließendem Wasser.",
        ],
        ["Fehlercodes", "E 18 Die Laugenpumpe ist verstopft."],
    ]
)
