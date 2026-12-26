"""Which tools PA governs in which chat, readable when the ledger is not.

Normally the ledger answers that. If it can't be opened, PA would have to block every tool of the host to be
sure that an action still waiting for its yes doesn't go out. This file next to the ledger answers it instead:
one SHA-256 line per (session, task, tool), added before the ledger commits the scope and never taken out. It holds
no names, arguments or approvals. It counts only with the COMPLETE line, which is written after everything that an
opened ledger held; without it the record says nothing and every tool stays blocked. Everyone who writes takes the lock
file beside it first, and a repair keeps the lines that are still whole: another process may be about to commit them.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable

_LINE = re.compile(r"[0-9a-f]{64}")
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


class ScopeRecord:
    def __init__(self, ledger: Path):
        self.ledger = Path(ledger)
        self.path = Path(f"{self.ledger}.scopes")

    @staticmethod
    def line(session_id: str, task_id: str, tool_name: str) -> str:
        return hashlib.sha256(json.dumps([session_id, task_id, tool_name], ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()

    def read(self) -> set[str] | None:
        """The recorded scopes, or None if they can't be known. Without a ledger and a record there never were any."""
        try:
            lines = self._lines()
        except FileNotFoundError:
            try:
                os.lstat(self.ledger)
            except FileNotFoundError:
                return set()
            except OSError:
                pass
            return None
        except (OSError, ValueError):
            return None
        # Every line ends with a line break, so a last one that was cut off shows.
        known = set(lines[:-1])
        return known if not lines[-1] and COMPLETE in known and all(_LINE.fullmatch(line) for line in known) else None

    def _lines(self) -> list[str]:
        handle = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW)
        try:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                raise OSError("the scope record is not a file")
            with open(handle, encoding="ascii", closefd=False) as text:
                return text.read().split("\n")
        finally:
            os.close(handle)

    @contextmanager
    def _locked(self):
        handle = os.open(f"{self.path}.lock", os.O_WRONLY | os.O_CREAT | _NOFOLLOW, 0o600)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
        finally:
            os.close(handle)

    def add(self, lines: Iterable[str]) -> None:
        """Add scopes that the ledger is about to commit. This never makes a record complete."""
        with self._locked():
            self._append(lines)

    def _append(self, lines: Iterable[str]) -> None:
        data = "".join(line + "\n" for line in lines).encode("ascii")
        handle = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | _NOFOLLOW, 0o600)
        try:
            if os.write(handle, data) != len(data):
                raise OSError("the scope record was not written completely")
            os.fsync(handle)
        finally:
            os.close(handle)

    def sync(self, lines: set[str]) -> None:
        """Bring the record up to the ledger, which was just read. A damaged or incomplete one is written anew.
        If that fails, the record goes: an old one would call itself complete."""
        try:
            if not self._covers(lines):
                with self._locked():
                    self._sync(lines)
        except OSError:
            if not self._covers(lines):
                try:
                    os.unlink(self.path)
                except OSError:
                    pass  # A folder that refuses this, too, or no record at all.
            raise

    def _covers(self, lines: set[str]) -> bool:
        known = self.read()
        return bool(known) and lines <= known

    def _sync(self, lines: set[str]) -> None:
        there, known = os.path.lexists(self.path), self.read()
        if known is None and there:
            try:
                lines = lines | {line for line in self._lines() if _LINE.fullmatch(line) and line != COMPLETE}
            except (OSError, ValueError):
                pass
            fresh = self.path.with_name(f"{self.path.name}.{os.getpid()}.new")
            handle = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _NOFOLLOW, 0o600)
            with open(handle, "w", encoding="ascii") as out:
                out.write("".join(line + "\n" for line in (*sorted(lines), COMPLETE)))
                out.flush()
                os.fsync(out.fileno())
            os.replace(fresh, self.path)
        elif not there or lines - known:
            self._append((*sorted(lines - (known or set())), *(() if known else (COMPLETE,))))


COMPLETE = ScopeRecord.line("", "", "")
