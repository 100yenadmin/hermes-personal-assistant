"""Which tools PA governs in which chat, readable when the ledger is not.

Normally the ledger answers that. If it can't be opened, PA would have to block every tool of the host to be
sure that an action still waiting for its yes doesn't go out. This folder next to the ledger answers it instead:
one empty file per (session, task, tool), named by its SHA-256, made before the ledger commits the scope and never
taken away. It holds no names, arguments or approvals. Making a file either works or doesn't, so nothing here is ever
half written, and processes can't undo each other's scopes. The record counts only with the COMPLETE file, which is
made after everything that an opened ledger held; without it every tool stays blocked.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable

_LINE = re.compile(r"[0-9a-f]{64}")
_FOLDER = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
COMPLETE = "complete"


class ScopeRecord:
    def __init__(self, ledger: Path):
        self.ledger = Path(ledger)
        self.path = Path(f"{self.ledger}.scopes")

    @staticmethod
    def line(session_id: str, task_id: str, tool_name: str) -> str:
        return hashlib.sha256(json.dumps([session_id, task_id, tool_name], ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()

    @contextmanager
    def _folder(self):
        handle = os.open(self.path, _FOLDER)
        try:
            yield handle
        finally:
            os.close(handle)

    def read(self) -> set[str] | None:
        """The recorded scopes, or None if they can't be known. Without a ledger and a record there never were any."""
        try:
            with self._folder() as folder:
                names = set(os.listdir(folder)) if os.access(self.path, os.W_OK) else set()  # What PA can't bring up to date may miss something.
        except FileNotFoundError:
            try:
                os.lstat(self.ledger)
            except FileNotFoundError:
                return set()
            except OSError:
                pass
            return None
        except OSError:
            return None
        return {name for name in names if _LINE.fullmatch(name)} if COMPLETE in names else None

    def add(self, names: Iterable[str]) -> None:
        """Record scopes that the ledger is about to commit. This never makes a record complete."""
        try:
            os.mkdir(self.path, 0o700)
        except FileExistsError:
            pass
        with self._folder() as folder:
            for name in names:
                try:  # Exclusive: without it, macOS can answer "not found" when two processes make the same file at once.
                    os.close(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder))
                except FileExistsError:
                    pass
            os.fsync(folder)

    def sync(self, scopes: set[str]) -> None:
        """Bring the record up to the ledger, which was just read. If that fails, the record isn't complete any more."""
        known = self.read()
        if known is not None and scopes <= known and os.path.lexists(self.path):
            return
        try:
            self.add(sorted(scopes - (known or set())))
            self.add([COMPLETE])
        except OSError:
            try:
                os.unlink(self.path / COMPLETE)
            except OSError:
                pass  # It wasn't there, or the folder refuses this, too.
            raise
