"""One entry point for every write, whoever calls it (MCP tool, CLI, eval).

The policy decides the rung for the path; the rung decides what an edit
becomes: refused, a proposal, or a hash-checked direct write. Every outcome is
a plain dict, so a conflict is an answer the agent can act on rather than an
exception it has to interpret.
"""

from __future__ import annotations

import os
from pathlib import Path

from .paths import UnsafePath, safe_path
from .policy import Policy
from .proposals import Proposals
from .store import STATE_DIR, Brain, Conflict, EditError

RETRY_HINT = ("re-read the document, re-apply your change to the current text, and "
              "retry with the new hash. Give up after two or three conflicts and "
              "hand the change to a human.")


class Service:
    def __init__(self, root: Path, actor: str = "agent", policy_path: Path | None = None,
                 *, _unsafe_no_lock: bool = False):
        self.brain = Brain(root, actor=actor, _unsafe_no_lock=_unsafe_no_lock)
        self.policy = Policy.load(policy_path or self.brain.root / STATE_DIR / "policy.yaml")
        self.proposals = Proposals(self.brain)

    @classmethod
    def from_env(cls) -> "Service":
        root = Path(os.environ.get("GROUNDED_BRAIN_ROOT", "demo_vault")).expanduser()
        policy = os.environ.get("GROUNDED_BRAIN_POLICY")
        return cls(root, actor=os.environ.get("GROUNDED_BRAIN_ACTOR", "agent"),
                   policy_path=Path(policy).expanduser() if policy else None)

    def rung(self, rel: str) -> str:
        return self.policy.rung_for(rel)

    def read(self, rel: str) -> dict:
        try:
            doc = self.brain.read(rel)
        except UnsafePath as e:
            return {"found": False, "status": "refused", "reason": str(e)}
        if doc is None:
            return {"found": False, "path": rel, "hash": None, "rung": self.rung(rel),
                    "note": "does not exist; to create it, write with base_hash null"}
        return {"found": True, "rung": self.rung(doc.path), **doc.as_dict()}

    def edit(self, op: str, rel: str, rationale: str = "", **args) -> dict:
        try:
            rel, _ = safe_path(self.brain.root, rel)
        except UnsafePath as e:
            self.brain.audit(op, str(rel)[:200], "refused", reason=str(e))
            return {"status": "refused", "reason": str(e)}
        rung = self.rung(rel)
        try:
            if rung == "read_only":
                self.brain.audit(op, rel, "refused", rung=rung)
                return {"status": "refused", "rung": rung, "path": rel,
                        "reason": "this document is read-only under the brain's policy"}
            if rung == "direct" or (rung == "append_only" and op == "append_entry"):
                return {**self.brain.apply(op, rel, **args), "rung": rung}
            return {**self.proposals.create(op, rel, args, rationale), "rung": rung}
        except Conflict as c:
            return {"status": "conflict", "rung": rung, "path": rel, "what": c.what,
                    "current_hash": c.current_hash, "current_text": c.current_text,
                    "hint": RETRY_HINT}
        except EditError as e:
            self.brain.audit(op, rel, "error", reason=str(e))
            return {"status": "error", "rung": rung, "path": rel, "reason": str(e)}
