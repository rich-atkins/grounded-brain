"""Proposals: the default rung. A write becomes a reviewable change, not an edit.

A proposal records the operation, its arguments and the hash the agent read.
Creating one never touches the brain's documents. A human applies it later
(``grounded-brain proposals apply <id>``), and applying goes through the same
hash-checked, locked write as a direct write: if the document moved since the
agent read it, the proposal is marked stale instead of overwriting anything.
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import uuid
from pathlib import Path

from .hashing import content_hash
from .paths import safe_path
from .store import Brain, Conflict


class Proposals:
    def __init__(self, brain: Brain):
        self.brain = brain
        self.dir = brain.state / "proposals"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, pid: str) -> Path:
        if not pid.isalnum():
            raise ValueError(f"bad proposal id {pid!r}")
        return self.dir / f"{pid}.json"

    def create(self, op: str, rel: str, args: dict, rationale: str = "") -> dict:
        rel, target = safe_path(self.brain.root, rel)
        current = target.read_text(encoding="utf-8") if target.exists() else None
        # Pre-check against what is there now: a proposal built on a version
        # that has already moved is refused at once, not queued to fail later.
        try:
            new_text = self.brain.candidate(op, rel, current, args)
        except Conflict as c:
            self.brain.audit("propose", rel, "conflict", base_hash=args.get("base_hash")
                             or args.get("base_section_hash"), current_hash=c.current_hash)
            raise
        pid = uuid.uuid4().hex[:10]
        record = {
            "id": pid, "status": "open", "op": op, "path": rel, "args": args,
            "rationale": rationale, "actor": self.brain.actor,
            "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "base_hash": content_hash(current) if current is not None else None,
            "preview_hash": content_hash(new_text),
        }
        self._path(pid).write_text(json.dumps(record, indent=2), encoding="utf-8")
        self.brain.audit("propose", rel, "proposed", proposal=pid, base_hash=record["base_hash"])
        return {"status": "proposed", "proposal_id": pid, "path": rel,
                "base_hash": record["base_hash"]}

    def get(self, pid: str) -> dict:
        return json.loads(self._path(pid).read_text(encoding="utf-8"))

    def list(self, status: str | None = "open") -> list[dict]:
        out = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.dir.glob("*.json"))]
        return [r for r in out if status is None or r["status"] == status]

    def diff(self, pid: str) -> str:
        r = self.get(pid)
        _, target = safe_path(self.brain.root, r["path"])
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        try:
            new = self.brain.candidate(r["op"], r["path"], current if target.exists() else None, r["args"])
        except Conflict:
            return f"(stale: {r['path']} has changed since this proposal was made)"
        return "".join(difflib.unified_diff(
            current.splitlines(keepends=True), new.splitlines(keepends=True),
            fromfile=f"a/{r['path']}", tofile=f"b/{r['path']}"))

    def _set(self, r: dict, status: str, **extra) -> None:
        r.update(status=status, **extra)
        self._path(r["id"]).write_text(json.dumps(r, indent=2), encoding="utf-8")

    def apply(self, pid: str, applied_by: str = "human") -> dict:
        r = self.get(pid)
        if r["status"] != "open":
            raise ValueError(f"proposal {pid} is {r['status']}, not open")
        try:
            res = self.brain.apply(r["op"], r["path"], **r["args"])
        except Conflict as c:
            self._set(r, "stale", current_hash=c.current_hash)
            return {"status": "stale", "proposal_id": pid, "current_hash": c.current_hash}
        self._set(r, "applied", applied_by=applied_by, applied_hash=res["hash"])
        return {"status": "applied", "proposal_id": pid, "hash": res["hash"]}

    def reject(self, pid: str, reason: str = "") -> dict:
        r = self.get(pid)
        self._set(r, "rejected", reason=reason)
        self.brain.audit("reject", r["path"], "rejected", proposal=pid)
        return {"status": "rejected", "proposal_id": pid}
