"""A Git server over HTTP for the tests of ``ci/publish-gh-pages.sh``.

It is a separate process, because the Home Assistant test harness blocks sockets in the
test process. It serves the repositories below a folder with ``git http-backend``, and
fails a push as the file ``plan`` in that folder says: 1 word for each push, in order.

* ``ok``: the push goes through. This is also the default after the last word.
* ``500``: HTTP 500, and the push does not land.
* ``landed``: the push lands, but the client gets HTTP 500.
* ``403``: HTTP 403.

A last word with ``*`` repeats. ``pushes`` gets 1 line for each push: the plan word.
``headers`` gets the Authorization header of each request.
"""

from __future__ import annotations

import gzip
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(sys.argv[1])
LOCK = threading.Lock()


def _next_word() -> str:
    with LOCK:
        plan = ROOT / "plan"
        words = plan.read_text().split() if plan.exists() else []
        word = words[0] if words else "ok"
        if not word.endswith("*"):
            plan.write_text(" ".join(words[1:]))
        word = word.rstrip("*")
        with (ROOT / "pushes").open("a") as log:
            log.write(f"{word}\n")
        return word


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None:
        """Print nothing."""

    def _body(self) -> bytes:
        if self.headers.get("Transfer-Encoding") == "chunked":
            parts = []
            while size := int(self.rfile.readline(), 16):
                parts.append(self.rfile.read(size))
                self.rfile.readline()
            self.rfile.readline()
            body = b"".join(parts)
        else:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return body

    def _reply(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve(self) -> None:
        body = self._body()
        with LOCK, (ROOT / "headers").open("a") as log:
            log.write(f"{self.headers.get('Authorization')}\n")
        path, _, query = self.path.partition("?")
        word = "ok"
        # Git first sends a 4-byte probe before a large push.
        if self.command == "POST" and path.endswith("receive-pack") and len(body) > 4:
            word = _next_word()
        if word in ("500", "403"):
            self._reply(int(word), [], b"")
            return
        done = subprocess.run(
            ["git", "http-backend"],
            input=body,
            capture_output=True,
            check=True,
            env={
                **os.environ,
                "GIT_PROJECT_ROOT": str(ROOT),
                "GIT_HTTP_EXPORT_ALL": "1",
                "GIT_PROTOCOL": self.headers.get("Git-Protocol", ""),
                "REQUEST_METHOD": self.command,
                "PATH_INFO": path,
                "QUERY_STRING": query,
                "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                "CONTENT_LENGTH": str(len(body)),
                "REMOTE_USER": "test",
            },
        ).stdout
        head, _, reply = done.partition(b"\r\n\r\n")
        headers = [
            (name, value.strip())
            for name, _, value in (
                ln.partition(":") for ln in head.decode().split("\r\n")
            )
        ]
        status = next((v for n, v in headers if n == "Status"), "200")
        if word == "landed":
            self._reply(500, [], b"")
            return
        self._reply(int(status[:3]), [h for h in headers if h[0] != "Status"], reply)

    do_GET = do_POST = _serve


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print(server.server_port, flush=True)
    server.serve_forever()
