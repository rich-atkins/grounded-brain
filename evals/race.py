"""The race eval: many writers, one document, count the writes that vanish.

Each writer does what a careful agent does: read the document and its hash,
append its own unique line, and write back with that hash. On a conflict it
re-reads and retries. Every write the server ACKNOWLEDGES as written should
still be in the file at the end. A lost update is an acknowledged line that
isn't.

Two modes, same hash check, same atomic rename:

  locked     check-and-write inside one critical section   -> must lose 0
  unlocked   check, then write, with a gap between them     -> must lose > 0

The unlocked run is the sabotage: if it ever loses nothing, the eval can no
longer tell the difference and proves nothing about the locked run.

Threads share one Brain and exercise the in-process lock (together with the
file lock it wraps); processes each have their own Brain and exercise
fcntl.flock (stdio MCP gives every client its own server process).
"""

from __future__ import annotations

import multiprocessing as mp
import tempfile
import threading
from pathlib import Path

from grounded_brain.store import Brain, Conflict

DOC = "race.md"


def _writer(root: str, wid: int, n: int, unsafe: bool, acked: list | None = None,
            brain: Brain | None = None) -> list[str]:
    brain = brain or Brain(Path(root), actor=f"w{wid}", _unsafe_no_lock=unsafe)
    mine = []
    for i in range(n):
        line = f"w{wid}-{i}"
        for _ in range(10_000):  # retries on conflict; bounded so a bug can't hang CI
            doc = brain.read(DOC)
            try:
                brain.apply("write", DOC, new_text=doc.text + line + "\n", base_hash=doc.hash)
                mine.append(line)
                break
            except Conflict:
                continue
    if acked is not None:
        acked.extend(mine)
    return mine


def _proc_entry(args):
    return _writer(*args)


def run(mode: str = "threads", writers: int = 8, per_writer: int = 50, unsafe: bool = False) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / DOC).write_text("# race\n", encoding="utf-8")
        Brain(root)  # creates the state dir once, up front
        if mode == "threads":
            acked: list[str] = []
            # One Brain shared by every thread, as in one server process
            # serving concurrent requests. Each write takes the per-document
            # thread lock, then the file lock, as in production.
            shared = Brain(root, actor="threads", _unsafe_no_lock=unsafe)
            ts = [threading.Thread(target=_writer, args=(str(root), w, per_writer, unsafe, acked, shared))
                  for w in range(writers)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        else:
            ctx = mp.get_context("spawn")
            with ctx.Pool(writers) as pool:
                acked = [x for part in pool.map(
                    _proc_entry, [(str(root), w, per_writer, unsafe) for w in range(writers)])
                    for x in part]
        final = set((root / DOC).read_text(encoding="utf-8").splitlines())
        lost = [a for a in acked if a not in final]
        return {"mode": mode, "locked": not unsafe, "attempted": writers * per_writer,
                "acknowledged": len(acked), "lost": len(lost)}


if __name__ == "__main__":
    for mode in ("threads", "processes"):
        for unsafe in (False, True):
            print(run(mode, unsafe=unsafe))
