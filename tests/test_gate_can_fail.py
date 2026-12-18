"""Each eval slice must go red when the thing it guards is broken.

A gate never seen failing proves nothing. Each test breaks one guarantee and
requires the matching slice to report it.
"""
import run_evals
from grounded_brain import policy as policy_mod
from grounded_brain import store as store_mod


def test_clean_build_passes():
    for fn in (run_evals.eval_conflict, run_evals.eval_sections, run_evals.eval_policy,
               run_evals.eval_proposals, run_evals.eval_paths):
        assert fn().failures == [], fn.__name__


def test_no_hash_check_is_caught(monkeypatch):
    monkeypatch.setattr(store_mod.Brain, "_check", staticmethod(lambda rel, cur, base: None))
    assert any("STALE-WRITE-ACCEPTED" in f for f in run_evals.eval_conflict().failures)


def test_whole_document_section_check_is_caught(monkeypatch):
    # Checking the whole-document hash instead of the section's hash makes two
    # edits to different sections conflict with each other.
    real = store_mod.Brain._replace_section

    def whole_doc(rel, current, section_id, new_text, base_section_hash):
        sec = {x.section_id: x.hash for x in store_mod.split_sections(rel, current)}
        if store_mod.content_hash(current) != whole_doc.seen.setdefault(rel, store_mod.content_hash(current)):
            raise store_mod.Conflict(rel, None, None)
        return real(rel, current, section_id, new_text, sec.get(section_id))

    whole_doc.seen = {}
    monkeypatch.setattr(store_mod.Brain, "_replace_section", staticmethod(whole_doc))
    assert any("SECTION-FALSE-CONFLICT" in f for f in run_evals.eval_sections().failures)


def test_fail_open_policy_is_caught(monkeypatch):
    monkeypatch.setattr(policy_mod.Policy, "rung_for", lambda self, path: "direct")
    assert any("READ-ONLY-WRITTEN" in f or "UNMATCHED" in f for f in run_evals.eval_policy().failures)


def test_proposals_writing_directly_is_caught(monkeypatch):
    from grounded_brain import service
    real = service.Service.rung
    monkeypatch.setattr(service.Service, "rung",
                        lambda self, rel: "direct" if real(self, rel) == "propose" else real(self, rel))
    assert any("PROPOSAL-MODIFIED-BRAIN" in f or "propose rung wrote" in f
               for f in run_evals.eval_proposals().failures)


def test_no_path_checks_is_caught(monkeypatch):
    from grounded_brain import paths, proposals, service
    def lax(root, rel):
        rel = rel or "empty.md"
        return rel, (root.resolve() / rel)
    for mod in (paths, service, store_mod, proposals):
        monkeypatch.setattr(mod, "safe_path", lax)
    assert any("PATH-" in f or "OUTSIDE" in f for f in run_evals.eval_paths().failures)


def test_aliased_paths_are_caught(monkeypatch):
    # The v0.1-draft safe_path: resolves symlinks and checks containment, but
    # lets a second name for the same file through (case alias, or a symlinked
    # folder that stays inside the brain).
    from grounded_brain import paths, proposals, service

    def resolve_only(root, rel):
        if not rel or rel.startswith(("/", "~")) or ".." in rel.split("/") \
                or any(x.startswith(".") for x in rel.split("/")) or not rel.endswith(".md"):
            raise paths.UnsafePath(rel)
        target = root.resolve() / rel
        if not str(target.parent.resolve()).startswith(str(root.resolve())):
            raise paths.UnsafePath(rel)
        if target.is_symlink():
            raise paths.UnsafePath(rel)
        return rel, target

    for mod in (paths, service, store_mod, proposals):
        monkeypatch.setattr(mod, "safe_path", resolve_only)
    fails = run_evals.eval_paths().failures
    assert any("PATH-ALIAS" in f for f in fails), fails
