"""Path safety: a write may only touch a markdown file inside the brain.

Every path an agent sends is untrusted. It must be relative, end in ``.md``,
contain no ``..`` and no hidden part (the ``.grounded-brain/`` state folder,
which holds the policy and the audit log, is hidden on purpose), and must
still resolve inside the root after symlinks are followed.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath


class UnsafePath(ValueError):
    pass


def safe_path(root: Path, rel: str) -> tuple[str, Path]:
    """Return (normalised relative posix path, absolute path) or raise UnsafePath."""
    if not isinstance(rel, str) or not rel.strip():
        raise UnsafePath("empty path")
    rel = rel.strip().replace("\\", "/")
    p = PurePosixPath(rel)
    if p.is_absolute() or rel.startswith("~"):
        raise UnsafePath(f"absolute paths are not allowed: {rel!r}")
    if any(part in ("..", "") for part in p.parts) or ".." in rel.split("/"):
        raise UnsafePath(f"'..' is not allowed: {rel!r}")
    if any(part.startswith(".") for part in p.parts):
        raise UnsafePath(f"hidden files and folders are not writable: {rel!r}")
    if p.suffix.lower() != ".md":
        raise UnsafePath(f"only markdown files (.md) are allowed: {rel!r}")
    root_real = root.resolve()
    # One document, one name. Walk the path one component at a time: no
    # component may be a symlink (in or out of the brain), and every component
    # that exists must match its on-disk name EXACTLY. Otherwise, on a
    # case-insensitive filesystem (macOS, Windows), "Decisions/x.md" is the same
    # file as "decisions/x.md" but matches a different policy rule and takes a
    # different lock, and the read-only rule and the lock are both bypassed.
    cur = root_real
    for part in p.parts:
        nxt = cur / part
        if nxt.is_symlink():
            raise UnsafePath(f"symlinks are not readable or writable: {rel!r}")
        if not nxt.exists():
            cur = nxt
            continue
        if part not in os.listdir(cur):
            raise UnsafePath(f"path does not match the on-disk name (check its case): {rel!r}")
        cur = nxt
    target = root_real / p.as_posix()
    if not _inside(target.parent.resolve(), root_real):
        raise UnsafePath(f"path escapes the brain: {rel!r}")
    return p.as_posix(), target


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False
