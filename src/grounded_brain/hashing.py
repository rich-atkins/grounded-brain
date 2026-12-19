"""grounded-hash/1: the content hash a write must match (docs/hash-spec.md).

The same spec as grounded-mcp's read side (v0.4+), tested against the same
vectors (tests/hash_vectors.json), so a hash an agent reads from grounded-mcp
is a valid ``base_hash`` here. Re-implemented rather than imported so this
package has no runtime dependency on the read server.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import yaml

HASH_SPEC = "grounded-hash/1"
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


def normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).rstrip("\n")


def content_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(normalise(text).encode("utf-8")).hexdigest()


def slugify(text: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"[\s_]+", "-", slug).strip("-")


@dataclass
class Section:
    section_id: str      # "path#heading-slug", or the path for the preamble
    heading: str
    start: int           # 0-based index into the file's lines (inclusive)
    end: int             # 0-based index into the file's lines (exclusive)
    text: str

    @property
    def hash(self) -> str:
        return content_hash(self.text)


def split_frontmatter(raw: str) -> tuple[dict, int]:
    """(frontmatter dict, number of file lines the frontmatter block occupies)."""
    if raw.startswith("---\n"):
        end = raw.find("\n---", 4)
        if end != -1:
            rest_start = raw.find("\n", end + 4)
            fm_text = raw[4:end]
            try:
                fm = yaml.safe_load(fm_text) or {}
                if not isinstance(fm, dict):
                    fm = {}
            except yaml.YAMLError:
                fm = {}
            consumed = raw[: rest_start + 1].count("\n") if rest_start != -1 else raw.count("\n")
            return fm, consumed
    return {}, 0


def split_sections(path: str, raw: str) -> list[Section]:
    """Heading-delimited sections, exactly as grounded-mcp splits them.

    Works on the file's own lines so a section can be replaced in place. The
    section TEXT (what is hashed) has leading and trailing blank lines removed,
    matching grounded-mcp; the line span covers what the section owns.
    """
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    _, offset = split_frontmatter(text)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    sections: list[Section] = []
    heading, start, buf = "", offset, []

    def flush(end: int) -> None:
        body = "\n".join(buf).strip("\n")
        if body.strip() or heading:
            sid = f"{path}#{slugify(heading)}" if heading else path
            sections.append(Section(sid, heading, start, end, body))

    for i in range(offset, len(lines)):
        m = HEADING_RE.match(lines[i])
        if m:
            flush(i)
            heading, start, buf = m.group(2).strip(), i, [lines[i]]
        else:
            buf.append(lines[i])
    flush(len(lines))
    return sections
