"""Nagebootste upstream voor het forkregister (B08-005): lokale wegwerp-git-repo's en een kleine HTTP-simulator die
dezelfde ``info/refs``- en ruwe-bestandsantwoorden geeft als een git-forge. Geen internet, nooit een echte upstream."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from dulwich import porcelain
from dulwich.repo import Repo

IDENT = b"Test <test@example.invalid>"


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    Repo.init(str(path)).close()
    return path


def commit(path: Path, files: dict[str, str | bytes | None], message: str = "wijziging") -> str:
    """Schrijf bestanden (``None`` = verwijderen; ``"->doel"`` = symlink), stage ze en commit. Geeft de volledige SHA."""
    for rel, content in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        if content is None:
            continue
        if isinstance(content, str) and content.startswith("->"):
            os.symlink(content[2:], target)
        else:
            target.write_bytes(content if isinstance(content, bytes) else content.encode())
    porcelain.add(str(path), paths=[str(path / rel) for rel in files])
    sha = porcelain.commit(str(path), message=message.encode(), author=IDENT, committer=IDENT)
    return sha.decode()


def baseline(upstream_repo: str, upstream_commit: str, **extra: Any) -> str:
    return json.dumps({"upstream_repo": upstream_repo, "upstream_commit": upstream_commit, **extra})


def head(path: Path) -> str:
    with Repo(str(path)) as repo:
        return str(repo.head().decode())


class GitSim:
    """HTTP-bron op loopback. ``modes[naam]``: ``redirect`` | ``429`` | ``503`` | ``groot`` | ``leeg`` | ``404``."""

    def __init__(self) -> None:
        self.repos: dict[str, Path] = {}
        self.modes: dict[str, str] = {}
        self.retry_after = "7200"
        self.requests: list[str] = []
        sim = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                sim.requests.append(self.path)
                name = self.path.lstrip("/").split("/", 1)[0]
                mode = sim.modes.get(name)
                if mode == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://elders.invalid/x")
                    self.end_headers()
                elif mode in ("429", "503"):
                    self.send_response(int(mode))
                    self.send_header("Retry-After", sim.retry_after)
                    self.end_headers()
                elif name not in sim.repos or mode == "404":
                    self.send_response(404)
                    self.end_headers()
                elif mode == "groot":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"x" * (2 * 1024 * 1024))
                elif mode == "leeg":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"001e# service=git-upload-pack\n0000")
                elif "/info/refs" in self.path:
                    self._refs(name)
                elif "/raw/commit/" in self.path:
                    self._raw(name)
                else:
                    self.send_response(404)
                    self.end_headers()

            def _refs(self, name: str) -> None:
                with Repo(str(sim.repos[name])) as repo:
                    refs = repo.get_refs()
                    refs[b"HEAD"] = repo.head()
                    lines = [(n, s) for n, s in sorted(refs.items(), key=lambda kv: kv[0] != b"HEAD")]
                body = b"001e# service=git-upload-pack\n0000"
                for i, (n, s) in enumerate(lines):
                    line = s + b" " + n + (b"\0multi_ack" if i == 0 else b"") + b"\n"
                    body += f"{len(line) + 4:04x}".encode() + line
                body += b"0000"
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def _raw(self, name: str) -> None:
                from appstore.forkregister import ForkError, LocalSource

                _, _, rest = self.path.partition("/raw/commit/")
                sha, _, rel = rest.partition("/")
                try:
                    data = LocalSource(str(sim.repos[name])).read(sha, rel)
                except ForkError:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"

    def url(self, name: str) -> str:
        return f"http://{self.host}/{name}"


@contextmanager
def git_sim() -> Iterator[GitSim]:
    sim = GitSim()
    sim.thread.start()
    try:
        yield sim
    finally:
        sim.server.shutdown()
        sim.server.server_close()
