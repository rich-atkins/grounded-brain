"""The write ladder, per document class.

Rungs, lowest first:

  read_only    no writes of any kind
  propose      writes become proposals a human applies (the default you want)
  append_only  new entries may be appended directly; any other change is a proposal
  direct       hash-checked writes land directly

A document class earns a higher rung on its track record; the rung lives in a
reviewed file (``.grounded-brain/policy.yaml``), which no tool can write to
because hidden paths are never writable. First matching rule wins. A path no
rule matches is read_only: the policy fails closed.

    rules:
      - {path: "decisions/**", rung: read_only}
      - {path: "journal/**",   rung: append_only}
      - {path: "runbooks/**",  rung: direct}
      - {path: "**",           rung: propose}
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from pathlib import Path

import yaml

RUNGS = ("read_only", "propose", "append_only", "direct")


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    pattern: str
    rung: str


def _match(pattern: str, path: str) -> bool:
    # "**" matches across folders; "dir/**" matches everything under dir.
    if pattern == "**":
        return True
    if pattern.endswith("/**"):
        return path.startswith(pattern[:-2])
    return fnmatch.fnmatchcase(path, pattern)


@dataclass
class Policy:
    rules: list[Rule]

    @classmethod
    def load(cls, path: Path) -> "Policy":
        """A missing, empty or malformed policy is an error, never "allow all"."""
        if not path.is_file():
            raise PolicyError(f"no policy file at {path}: refusing to guess what may be written")
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        raw = data.get("rules") if isinstance(data, dict) else None
        if not isinstance(raw, list) or not raw:
            raise PolicyError(f"{path}: 'rules' must be a non-empty list")
        rules = []
        for i, r in enumerate(raw):
            if not isinstance(r, dict) or not isinstance(r.get("path"), str):
                raise PolicyError(f"{path}: rule {i} needs a 'path' string")
            rung = r.get("rung")
            if rung not in RUNGS:
                raise PolicyError(f"{path}: rule {i} has unknown rung {rung!r}; use one of {RUNGS}")
            rules.append(Rule(r["path"], rung))
        return cls(rules)

    def rung_for(self, path: str) -> str:
        for rule in self.rules:
            if _match(rule.pattern, path):
                return rule.rung
        return "read_only"
