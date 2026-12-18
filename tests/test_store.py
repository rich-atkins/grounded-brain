import json
import shutil
from pathlib import Path

import pytest

from grounded_brain.policy import Policy
from grounded_brain.service import Service

DEMO = Path(__file__).parent.parent / "demo_vault"


@pytest.fixture
def svc(tmp_path):
    shutil.copytree(DEMO, tmp_path / "brain",
                    ignore=shutil.ignore_patterns("audit.jsonl", "proposals", "locks"))
    return Service(tmp_path / "brain", actor="tester")


def test_read_carries_hash_owner_and_sections(svc):
    d = svc.read("runbooks/deploy.md")
    assert d["found"] and d["hash"].startswith("sha256:")
    assert d["owner"] == "Tom Okafor" and d["last_verified"] == "2026-10-05"
    assert d["rung"] == "direct"
    assert [s["section_id"] for s in d["sections"]] == [
        "runbooks/deploy.md#deploy-runbook", "runbooks/deploy.md#canary", "runbooks/deploy.md#rollback"]
    json.dumps(d)


def test_section_replace_keeps_layout(svc):
    p = "runbooks/deploy.md"
    d = svc.read(p)
    h = {s["section_id"]: s["hash"] for s in d["sections"]}
    svc.edit("replace_section", p, section_id=p + "#canary",
             new_text="## Canary\n\n10% for 15 minutes.", base_section_hash=h[p + "#canary"])
    text = (svc.brain.root / p).read_text()
    assert "## Canary\n\n10% for 15 minutes.\n\n## Rollback\n" in text
    assert text.endswith("about 90 seconds.\n")


def test_audit_log_records_before_and_after(svc):
    p = "runbooks/deploy.md"
    d = svc.read(p)
    svc.edit("replace_exact", p, old_text="90", new_text="60", base_hash=d["hash"])
    svc.edit("replace_exact", p, old_text="60", new_text="45", base_hash=d["hash"])  # stale
    log = [json.loads(x) for x in (svc.brain.state / "audit.jsonl").read_text().splitlines()]
    assert [e["result"] for e in log] == ["written", "conflict"]
    assert log[0]["before"] == d["hash"] and log[0]["actor"] == "tester"


def test_append_entries_are_marked_and_ordered(svc):
    p = "journal/team-log.md"
    svc.edit("append_entry", p, text="first")
    svc.edit("append_entry", p, text="second")
    text = (svc.brain.root / p).read_text()
    assert text.index("first") < text.index("second")
    assert text.count("<!-- entry ") == 2 and "tester" in text


def test_first_rule_wins(tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text("rules:\n  - {path: 'a/secret.md', rung: read_only}\n  - {path: 'a/**', rung: direct}\n")
    pol = Policy.load(f)
    assert pol.rung_for("a/secret.md") == "read_only"
    assert pol.rung_for("a/b/c.md") == "direct"
    assert pol.rung_for("b.md") == "read_only"


def test_cli_apply_and_stale(svc, monkeypatch, capsys):
    from grounded_brain import cli
    p = "context/architecture.md"
    d = svc.read(p)
    a = svc.edit("replace_exact", p, old_text="nightly", new_text="hourly", base_hash=d["hash"])
    b = svc.edit("replace_exact", p, old_text="Postgres", new_text="MySQL", base_hash=d["hash"])
    monkeypatch.setenv("GROUNDED_BRAIN_ROOT", str(svc.brain.root))
    assert cli.main(["proposals", "list"]) == 0
    assert a["proposal_id"] in capsys.readouterr().out
    assert cli.main(["proposals", "apply", a["proposal_id"]]) == 0
    assert cli.main(["proposals", "apply", b["proposal_id"]]) == 2   # doc moved: stale
    assert "hourly" in (svc.brain.root / p).read_text()


def test_write_keeps_file_mode(svc):
    import os
    import stat
    p = "runbooks/deploy.md"
    f = svc.brain.root / p
    os.chmod(f, 0o664)
    d = svc.read(p)
    assert svc.edit("replace_exact", p, old_text="90", new_text="60", base_hash=d["hash"])["status"] == "written"
    assert stat.S_IMODE(f.stat().st_mode) == 0o664
    assert svc.edit("write", "runbooks/new.md", new_text="# New\n", base_hash=None)["status"] == "written"
    umask = os.umask(0)
    os.umask(umask)
    assert stat.S_IMODE((svc.brain.root / "runbooks/new.md").stat().st_mode) == 0o666 & ~umask


def test_ambiguous_section_id_is_refused(svc):
    p = "runbooks/dup.md"
    svc.edit("write", p, new_text="# Dup\n\n## Notes\n\na\n\n## Notes\n\nb\n", base_hash=None)
    d = svc.read(p)
    notes = [s for s in d["sections"] if s["section_id"] == p + "#notes"]
    assert len(notes) == 2
    r = svc.edit("replace_section", p, section_id=p + "#notes", new_text="## Notes\n\nc",
                 base_section_hash=notes[0]["hash"])
    assert r["status"] == "error" and "ambiguous" in r["reason"]
    assert (svc.brain.root / p).read_text().count("## Notes") == 2
