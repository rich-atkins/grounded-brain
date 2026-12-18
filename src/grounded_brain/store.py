"""The brain on disk, and the one rule that makes shared writes safe.

Every write carries the hash of what the writer read. The server re-reads the
document, recomputes the hash and compares, and the comparison and the write
happen inside ONE critical section:

  * a threading lock per document, for concurrent requests in this process
  * an exclusive ``fcntl.flock`` on a per-document lock file, for other
    processes (stdio MCP starts one server process per client, so three
    engineers means three processes over one set of files)

Without the lock, the hash check still runs and still passes, and another
writer lands in the gap between check and write. Measured with the race eval
in this repo: with the same hash check and the same atomic rename, check-then-
write lost between about two thirds and three quarters of acknowledged writes
under contention in our runs; check-and-write under the lock lost none.

A lock alone is not enough either. It stops two writers tearing a file; it does
nothing for the agent that read a document an hour ago and writes now. The
hash catches that. You need both.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from .hashing import HASH_SPEC, content_hash, split_frontmatter, split_sections
from .paths import safe_path

if sys.platform == "win32":  # pragma: no cover
    raise ImportError("grounded-brain v0.1 needs POSIX file locks (fcntl); Windows is not supported yet")

import fcntl  # noqa: E402

STATE_DIR = ".grounded-brain"


class Conflict(Exception):
    """The document (or section) changed since the writer read it."""

    def __init__(self, path: str, current_hash: str | None, current_text: str | None,
                 what: str = "document"):
        super().__init__(f"{what} changed since you read it: {path}")
        self.path = path
        self.current_hash = current_hash
        self.current_text = current_text
        self.what = what


class EditError(ValueError):
    """The edit itself is malformed (missing section, text not found once...)."""


@dataclass
class Doc:
    path: str
    text: str
    hash: str
    owner: str | None
    last_verified: str | None
    sections: list[dict]

    def as_dict(self) -> dict:
        return {
            "path": self.path, "hash": self.hash, "hash_spec": HASH_SPEC,
            "owner": self.owner, "last_verified": self.last_verified,
            "sections": self.sections, "text": self.text,
        }


class Brain:
    def __init__(self, root: Path, actor: str = "agent", *, _unsafe_no_lock: bool = False):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise FileNotFoundError(f"brain root not found: {self.root}")
        self.state = self.root / STATE_DIR
        (self.state / "locks").mkdir(parents=True, exist_ok=True)
        self.actor = actor
        self._thread_locks: dict[str, threading.Lock] = {}
        self._registry = threading.Lock()
        # Test hook ONLY: the race eval turns the lock off to prove it can see
        # the difference. Never set this outside evals and tests.
        self._unsafe_no_lock = _unsafe_no_lock

    # -- reading -------------------------------------------------------------

    def _load(self, rel: str) -> tuple[str, Path, str | None]:
        rel, target = safe_path(self.root, rel)
        if not target.exists():
            return rel, target, None
        return rel, target, target.read_text(encoding="utf-8")

    def read(self, rel: str) -> Doc | None:
        rel, _, text = self._load(rel)
        if text is None:
            return None
        fm, _ = split_frontmatter(text.replace("\r\n", "\n"))
        lv = fm.get("last_verified")
        return Doc(
            path=rel, text=text, hash=content_hash(text),
            owner=fm.get("owner") if isinstance(fm.get("owner"), str) else None,
            last_verified=lv.isoformat() if hasattr(lv, "isoformat") else (lv if isinstance(lv, str) else None),
            sections=[{"section_id": s.section_id, "heading": s.heading or None, "hash": s.hash}
                      for s in split_sections(rel, text)],
        )

    def list_docs(self, prefix: str = "") -> list[str]:
        out = []
        for p in sorted(self.root.rglob("*.md")):
            rel = p.relative_to(self.root).as_posix()
            if any(part.startswith(".") for part in Path(rel).parts):
                continue
            if rel.startswith(prefix):
                out.append(rel)
        return out

    # -- the critical section ----------------------------------------------

    @contextlib.contextmanager
    def _locked(self, rel: str):
        if self._unsafe_no_lock:
            yield
            return
        with self._registry:
            tl = self._thread_locks.setdefault(rel, threading.Lock())
        lock_file = self.state / "locks" / (content_hash(rel)[7:23] + ".lock")
        with tl, open(lock_file, "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _atomic_write(self, target: Path, text: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        # mkstemp creates 0600; os.replace would carry that onto the document
        # and lock every other engineer on the host out of it. Keep the
        # existing mode, or use the umask default for a new file.
        if target.exists():
            mode = target.stat().st_mode & 0o7777
        else:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".gb-", suffix=".tmp")
        try:
            os.fchmod(fd, mode)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)  # atomic on POSIX: readers see old or new, never half
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            raise

    def audit(self, op: str, path: str, result: str, **extra) -> None:
        entry = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                 "actor": self.actor, "op": op, "path": path, "result": result, **extra}
        log = self.state / "audit.jsonl"
        with open(log, "a", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
            fh.flush()
            fcntl.flock(fh, fcntl.LOCK_UN)

    # -- candidate computation (pure: no writes) -----------------------------

    @staticmethod
    def _check(rel: str, current: str | None, base_hash: str | None) -> None:
        """base_hash=None means 'I expect the file not to exist yet'."""
        if current is None:
            if base_hash is not None:
                raise Conflict(rel, None, None)
            return
        if base_hash is None or content_hash(current) != base_hash:
            raise Conflict(rel, content_hash(current), current)

    def candidate(self, op: str, rel: str, current: str | None, args: dict) -> str:
        """The new full text an edit would produce against ``current``, or raise
        Conflict / EditError. Called inside the lock for direct writes, and
        outside it (as a pre-check) for proposals."""
        if op == "write":
            self._check(rel, current, args.get("base_hash"))
            return args["new_text"]
        if current is None:
            raise EditError(f"document does not exist: {rel}")
        if op == "replace_exact":
            self._check(rel, current, args["base_hash"])
            old, new = args["old_text"], args["new_text"]
            count = current.count(old) if old else 0
            if count != 1:
                raise EditError(f"old_text must occur exactly once; found {count}")
            return current.replace(old, new, 1)
        if op == "replace_section":
            return self._replace_section(rel, current, args["section_id"],
                                         args["new_text"], args["base_section_hash"])
        if op == "append_entry":
            return self._append(current, args["text"])
        raise EditError(f"unknown operation {op!r}")

    @staticmethod
    def _replace_section(rel, current, section_id, new_text, base_section_hash) -> str:
        matches = [s for s in split_sections(rel, current) if s.section_id == section_id]
        if len(matches) > 1:
            raise EditError(f"section id {section_id} is ambiguous: {len(matches)} headings share it; "
                            "use replace_exact or write_doc instead")
        sec = matches[0] if matches else None
        if sec is None:
            raise Conflict(rel, content_hash(current), current, what=f"section {section_id}")
        if sec.hash != base_section_hash:
            # Only THIS section is compared: an edit elsewhere in the document
            # is not a conflict.
            raise Conflict(rel, sec.hash, sec.text, what=f"section {section_id}")
        lines = current.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        trailing_nl = current.endswith("\n")
        if trailing_nl:
            lines = lines[:-1]
        span = lines[sec.start:sec.end]
        blank_tail = len(span) - len("\n".join(span).rstrip("\n").split("\n")) if span else 0
        replacement = new_text.rstrip("\n").split("\n") + [""] * blank_tail
        out = lines[:sec.start] + replacement + lines[sec.end:]
        return "\n".join(out) + ("\n" if trailing_nl else "")

    def _append(self, current: str, text: str) -> str:
        entry_id = uuid.uuid4().hex[:8]
        stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        block = f"<!-- entry {entry_id} {stamp} {self.actor} -->\n{text.strip()}\n"
        sep = "" if current.endswith("\n\n") else ("\n" if current.endswith("\n") else "\n\n")
        return current + sep + block

    # -- direct write ----------------------------------------------------------

    def apply(self, op: str, rel: str, **args) -> dict:
        """Check and write in one critical section. Returns the new hash."""
        rel, target = safe_path(self.root, rel)
        with self._locked(rel):
            current = target.read_text(encoding="utf-8") if target.exists() else None
            base = content_hash(current) if current is not None else None
            try:
                new_text = self.candidate(op, rel, current, args)
            except Conflict as c:
                self.audit(op, rel, "conflict", base_hash=args.get("base_hash")
                           or args.get("base_section_hash"), current_hash=c.current_hash)
                raise
            self._atomic_write(target, new_text)
            new_hash = content_hash(new_text)
            self.audit(op, rel, "written", before=base, after=new_hash)
        return {"status": "written", "path": rel, "hash": new_hash}
