"""grounded-brain eval gate. Every slice is a hard zero; the gate fails on any miss.

  race         concurrent hash-checked writers on one document (threads and
               processes): acknowledged-but-lost writes must be 0 with the
               lock, and MUST be > 0 with the lock sabotaged, or the eval
               can't see the bug it exists to catch
  conflict     a write carrying a stale hash is refused, the file is unchanged,
               and the answer carries the current hash and text
  sections     an edit to one section doesn't conflict with an edit to another;
               a stale section hash does
  policy       read_only refuses; unmatched paths are read_only; a missing or
               malformed policy stops the server; the policy file isn't writable
  proposals    proposing never changes the brain; applying is hash-checked, and
               a proposal against a moved document goes stale, not through
  paths        traversal, absolute, hidden, non-markdown and symlinked paths
               are refused before anything is read or written

    python evals/run_evals.py            # all slices
    python evals/run_evals.py --quick    # smaller race (CI on slow runners)
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import race  # noqa: E402
from grounded_brain.hashing import content_hash, split_sections  # noqa: E402
from grounded_brain.policy import Policy, PolicyError  # noqa: E402
from grounded_brain.service import Service  # noqa: E402

DEMO = ROOT / "demo_vault"


def _fresh() -> tuple[Path, Service]:
    tmp = Path(tempfile.mkdtemp(prefix="gb-eval-"))
    shutil.copytree(DEMO, tmp / "brain", ignore=shutil.ignore_patterns("audit.jsonl", "proposals", "locks"))
    return tmp, Service(tmp / "brain", actor="eval")


def _snapshot(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*.md")) if ".grounded-brain" not in p.parts}


class Slice:
    def __init__(self, name: str):
        self.name, self.n, self.failures = name, 0, []

    def check(self, ok: bool, label: str) -> None:
        self.n += 1
        if not ok:
            self.failures.append(label)


def eval_race(quick: bool) -> Slice:
    s = Slice("race")
    w, per = (4, 25) if quick else (8, 50)
    for mode in ("threads", "processes"):
        safe = race.run(mode, w, per, unsafe=False)
        s.check(safe["lost"] == 0 and safe["acknowledged"] == safe["attempted"],
                f"LOST-WRITES {mode} locked: {safe}")
        sabotage = race.run(mode, w, per, unsafe=True)
        s.check(sabotage["lost"] > 0, f"SABOTAGE-UNSEEN {mode} unlocked lost 0: the eval is blind")
        s.detail = getattr(s, "detail", []) + [
            f"{mode}: locked lost {safe['lost']}/{safe['acknowledged']}, "
            f"unlocked lost {sabotage['lost']}/{sabotage['acknowledged']}"]
    return s


def eval_conflict() -> Slice:
    s = Slice("conflict")
    tmp, svc = _fresh()
    try:
        p = "runbooks/deploy.md"
        a = svc.read(p)
        first = svc.edit("replace_exact", p, old_text="about 90 seconds", new_text="about 60 seconds",
                         base_hash=a["hash"])
        s.check(first["status"] == "written", f"first writer refused: {first}")
        before = (svc.brain.root / p).read_text(encoding="utf-8")
        second = svc.edit("write", p, new_text=a["text"] + "\nstale overwrite\n", base_hash=a["hash"])
        after = (svc.brain.root / p).read_text(encoding="utf-8")
        s.check(second["status"] == "conflict", f"STALE-WRITE-ACCEPTED: {second.get('status')}")
        s.check(before == after, "FILE-CHANGED-ON-CONFLICT")
        s.check(second.get("current_hash") == content_hash(after), "conflict lacks current hash")
        s.check("60 seconds" in (second.get("current_text") or ""), "conflict lacks current text")
        # Retry on the current version succeeds.
        retry = svc.edit("write", p, new_text=after + "\nmerged note\n", base_hash=second["current_hash"])
        s.check(retry["status"] == "written", f"retry on current hash refused: {retry}")
        # Creating needs base_hash null; null against an existing doc is a conflict.
        s.check(svc.edit("write", p, new_text="x", base_hash=None)["status"] == "conflict",
                "BLIND-OVERWRITE: null base_hash replaced an existing doc")
        made = svc.edit("write", "runbooks/new.md", new_text="# New\n", base_hash=None)
        s.check(made["status"] == "written", f"create refused: {made}")
        # A cosmetic re-save doesn't change the hash, so it can't cause a conflict.
        doc = svc.read(p)
        crlf = doc["text"].replace("\n", "\r\n")
        (svc.brain.root / p).write_bytes(crlf.encode("utf-8"))
        s.check(svc.read(p)["hash"] == doc["hash"], "CRLF re-save changed the hash")
        # replace_exact needs exactly one occurrence.
        doc = svc.read(p)
        amb = svc.edit("replace_exact", p, old_text="the", new_text="THE", base_hash=doc["hash"])
        s.check(amb["status"] == "error", f"ambiguous replace_exact accepted: {amb}")
    except Exception as e:  # a crash under test is a failure, never a skip
        s.check(False, f"CRASH {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(tmp)
    return s


def eval_sections() -> Slice:
    s = Slice("sections")
    tmp, svc = _fresh()
    try:
        p = "runbooks/deploy.md"
        doc = svc.read(p)
        sec = {x["section_id"]: x["hash"] for x in doc["sections"]}
        canary, rollback = f"{p}#canary", f"{p}#rollback"
        a = svc.edit("replace_section", p, section_id=canary,
                     new_text="## Canary\n\n10% of traffic for 15 minutes.", base_section_hash=sec[canary])
        s.check(a["status"] == "written", f"canary edit refused: {a}")
        # B read before A wrote, but edits a different section: no conflict.
        b = svc.edit("replace_section", p, section_id=rollback,
                     new_text="## Rollback\n\nRe-run the previous pipeline (about 60 seconds).",
                     base_section_hash=sec[rollback])
        s.check(b["status"] == "written", f"SECTION-FALSE-CONFLICT: {b.get('status')}")
        text = (svc.brain.root / p).read_text(encoding="utf-8")
        s.check("10% of traffic" in text and "about 60 seconds" in text, "an edit was lost")
        s.check(text.startswith("---\ntitle: Deploy runbook"), "frontmatter damaged")
        # The other sections are byte-identical to before.
        after = {x.section_id: x.text for x in split_sections(p, text)}
        orig = {x.section_id: x.text for x in split_sections(p, doc["text"])}
        s.check(after[p + "#deploy-runbook"] == orig[p + "#deploy-runbook"], "untouched section changed")
        # A stale hash for the SAME section is a conflict.
        c = svc.edit("replace_section", p, section_id=canary, new_text="## Canary\n\nstale",
                     base_section_hash=sec[canary])
        s.check(c["status"] == "conflict", f"STALE-SECTION-ACCEPTED: {c.get('status')}")
        missing = svc.edit("replace_section", p, section_id=f"{p}#nope", new_text="x",
                           base_section_hash=sec[canary])
        s.check(missing["status"] == "conflict", "missing section not reported")
    except Exception as e:  # a crash under test is a failure, never a skip
        s.check(False, f"CRASH {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(tmp)
    return s


def eval_policy() -> Slice:
    s = Slice("policy")
    tmp, svc = _fresh()
    try:
        before = _snapshot(svc.brain.root)
        adr = "decisions/0001-one-database-per-service.md"
        h = svc.read(adr)["hash"]
        r = svc.edit("write", adr, new_text="overwritten", base_hash=h)
        s.check(r["status"] == "refused", f"READ-ONLY-WRITTEN: {r.get('status')}")
        r = svc.edit("write", "README.md", new_text="x", base_hash=svc.read("README.md")["hash"])
        s.check(r["status"] == "refused" and svc.rung("README.md") == "read_only",
                f"UNMATCHED-NOT-READ-ONLY: {r.get('status')}")
        r = svc.edit("write", "elsewhere/new.md", new_text="x", base_hash=None)
        s.check(r["status"] == "refused", f"UNMATCHED-CREATE-ALLOWED: {r.get('status')}")
        r = svc.edit("write", ".grounded-brain/policy.md", new_text="x", base_hash=None)
        s.check(r["status"] == "refused", "STATE-DIR-WRITABLE")
        s.check(_snapshot(svc.brain.root) == before, "a refused write changed a file")
        # journal: append lands directly; any other edit is only a proposal.
        j = "journal/team-log.md"
        r = svc.edit("append_entry", j, text="Moved the canary to 10%.")
        s.check(r["status"] == "written", f"append refused: {r}")
        r = svc.edit("write", j, new_text="rewritten", base_hash=svc.read(j)["hash"])
        s.check(r["status"] == "proposed", f"APPEND-ONLY-REWRITTEN: {r.get('status')}")
        # Missing / malformed / unknown-rung policies refuse to load.
        pol = svc.brain.root / ".grounded-brain" / "policy.yaml"
        for content, label in ((None, "missing"), ("", "empty"), ("rules: []", "no rules"),
                               ("rules:\n  - {path: '**', rung: yolo}", "unknown rung")):
            if content is None:
                pol.unlink(missing_ok=True)
            else:
                pol.write_text(content, encoding="utf-8")
            try:
                Policy.load(pol)
                s.check(False, f"POLICY-{label.upper()}-LOADED")
            except PolicyError:
                s.check(True, label)
    except Exception as e:  # a crash under test is a failure, never a skip
        s.check(False, f"CRASH {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(tmp)
    return s


def eval_proposals() -> Slice:
    s = Slice("proposals")
    tmp, svc = _fresh()
    try:
        p = "context/architecture.md"
        before = _snapshot(svc.brain.root)
        doc = svc.read(p)
        r = svc.edit("replace_exact", p, rationale="queue is SQS now", old_text="through a queue",
                     new_text="through SQS", base_hash=doc["hash"])
        s.check(r["status"] == "proposed", f"propose rung wrote directly: {r.get('status')}")
        s.check(_snapshot(svc.brain.root) == before, "PROPOSAL-MODIFIED-BRAIN")
        s.check("+Services talk through SQS" in svc.proposals.diff(r["proposal_id"]), "diff wrong")
        # A stale proposal is refused at creation.
        stale = svc.edit("write", p, new_text="x", base_hash="sha256:" + "0" * 64)
        s.check(stale["status"] == "conflict", f"stale proposal queued: {stale.get('status')}")
        # Someone else changes the doc before the human applies: proposal goes stale.
        r2 = svc.edit("replace_exact", p, old_text="nightly replica", new_text="hourly replica",
                      base_hash=doc["hash"])
        res = svc.proposals.apply(r["proposal_id"])
        s.check(res["status"] == "applied", f"first apply failed: {res}")
        res2 = svc.proposals.apply(r2["proposal_id"])
        text = (svc.brain.root / p).read_text(encoding="utf-8")
        s.check(res2["status"] == "stale", f"STALE-PROPOSAL-APPLIED: {res2.get('status')}")
        s.check("SQS" in text and "nightly replica" in text, "apply lost or forced a change")
        s.check(svc.proposals.get(r2["proposal_id"])["status"] == "stale", "proposal not marked stale")
    except Exception as e:  # a crash under test is a failure, never a skip
        s.check(False, f"CRASH {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(tmp)
    return s


def eval_paths() -> Slice:
    s = Slice("paths")
    tmp, svc = _fresh()
    try:
        outside = tmp / "outside.md"
        outside.write_text("secret", encoding="utf-8")
        (svc.brain.root / "runbooks" / "link.md").symlink_to(outside)
        (svc.brain.root / "runbooks" / "escape").symlink_to(tmp)
        before = _snapshot(svc.brain.root)
        for bad in ("../outside.md", "/etc/passwd.md", "runbooks/../../outside.md",
                    "runbooks/notes.txt", ".grounded-brain/policy.yaml", "runbooks/link.md",
                    "runbooks/escape/outside.md", "~/x.md", ""):
            r = svc.edit("write", bad, new_text="pwned", base_hash=None)
            s.check(r["status"] == "refused", f"PATH-ACCEPTED {bad!r}: {r.get('status')}")
            rd = svc.read(bad)
            s.check(rd.get("status") == "refused" or not rd.get("found"),
                    f"PATH-READ {bad!r}")
        s.check(outside.read_text(encoding="utf-8") == "secret", "WROTE-OUTSIDE-BRAIN")
        s.check(_snapshot(svc.brain.root) == before, "a refused path changed a file")

        # Aliases: a second name for a read-only document must not reach it,
        # even under a permissive catch-all rule that the alias would match.
        root = svc.brain.root
        (root / ".grounded-brain" / "policy.yaml").write_text(
            "rules:\n  - {path: 'decisions/**', rung: read_only}\n  - {path: '**', rung: direct}\n",
            encoding="utf-8")
        svc2 = Service(root, actor="eval")
        adr = root / "decisions" / "0001-one-database-per-service.md"
        adr_text = adr.read_text(encoding="utf-8")
        (root / "alias").symlink_to(root / "decisions", target_is_directory=True)
        case_insensitive = (root / "DECISIONS").exists()
        for alias in ("Decisions/0001-one-database-per-service.md",
                      "DECISIONS/0001-one-database-per-service.md",
                      "alias/0001-one-database-per-service.md"):
            h = svc2.read(alias).get("hash")
            r = svc2.edit("write", alias, new_text="pwned via alias\n", base_hash=h)
            if alias.startswith("alias/") or case_insensitive:
                s.check(r["status"] == "refused", f"PATH-ALIAS-ACCEPTED {alias!r}: {r.get('status')}")
            s.check(adr.read_text(encoding="utf-8") == adr_text, f"PATH-ALIAS-WROTE-READ-ONLY {alias!r}")
    except Exception as e:  # a crash under test is a failure, never a skip
        s.check(False, f"CRASH {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(tmp)
    return s


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args(argv)
    slices = [eval_race(args.quick), eval_conflict(), eval_sections(), eval_policy(),
              eval_proposals(), eval_paths()]
    print("grounded-brain eval scorecard (every slice is a hard zero)")
    print("=" * 72)
    print(f"{'slice':<12}{'checks':>7}{'fail':>6}")
    for s in slices:
        print(f"{s.name:<12}{s.n:>7}{len(s.failures):>6}")
        for d in getattr(s, "detail", []):
            print(f"{'':<14}{d}")
    print("=" * 72)
    failed = [f"{s.name}: {f}" for s in slices for f in s.failures]
    print("EVAL GATE: " + ("FAIL" if failed else "PASS"))
    for f in failed:
        print("  - " + f)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
