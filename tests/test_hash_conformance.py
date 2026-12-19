"""grounded-hash/1 conformance: the same vectors grounded-mcp tests against.

If this file fails, a hash an agent reads from grounded-mcp is no longer a
valid base_hash here. tests/hash_vectors.json and docs/hash-spec.md are copies
of grounded-mcp's; change them in both repos or neither.
"""
import json
from pathlib import Path

import pytest

from grounded_brain.hashing import HASH_SPEC, content_hash, normalise, split_sections

VECTORS = json.loads((Path(__file__).parent / "hash_vectors.json").read_text(encoding="utf-8"))


def test_spec_name():
    assert VECTORS["spec"] == HASH_SPEC


@pytest.mark.parametrize("v", VECTORS["text_vectors"], ids=lambda v: v["name"])
def test_text_vectors(v):
    assert normalise(v["input"]) == v["normalised"]
    assert content_hash(v["input"]) == v["hash"]


def test_document_vector():
    doc = VECTORS["document_vector"]
    assert content_hash(doc["input"]) == doc["note_hash"]
    got = [(s.section_id, s.hash) for s in split_sections(doc["path"], doc["input"])]
    assert got == [(s["citation_id"], s["hash"]) for s in doc["sections"]]


@pytest.mark.parametrize("v", VECTORS["split_vectors"], ids=lambda v: v["name"])
def test_split_vectors(v, tmp_path):
    # Read the file the way the store does, so newline handling is covered too.
    (tmp_path / v["path"]).write_text(v["input"], encoding="utf-8", newline="")
    raw = (tmp_path / v["path"]).read_text(encoding="utf-8")
    got = [(s.section_id, s.hash) for s in split_sections(v["path"], raw)]
    assert got == [(s["citation_id"], s["hash"]) for s in v["sections"]]
