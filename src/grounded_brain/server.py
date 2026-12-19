"""MCP surface: read with a hash, write only with the hash you read.

Every write tool takes the hash the agent read (``base_hash``, or a section's
``base_section_hash``). The server compares it with the current version and
writes in the same locked step, or answers ``conflict`` with the current hash
and text. Hashes from grounded-mcp v0.4+ reads are valid here (same spec).

What a write becomes depends on the document's rung in the policy file:
refused (read_only), a proposal a human applies (propose, the default), or a
direct write (direct; append_only allows only append_entry directly).

stdio, one actor per process (GROUNDED_BRAIN_ACTOR). Several processes may
serve the same brain at once: the file lock covers them.
"""

from __future__ import annotations

from mcp.server import MCPServer

from .service import Service


def build_server(service: Service | None = None) -> MCPServer:
    svc = service or Service.from_env()
    mcp = MCPServer(
        "grounded-brain",
        instructions=(
            "A shared markdown brain for a team and its agents. Before any "
            "non-trivial task, read the relevant docs. Write back what you learn. "
            "Every write must carry the hash you read: read_doc first, then pass "
            "its hash (or a section's hash) as base_hash. If a write returns "
            "status=conflict, someone changed the document since you read it: "
            "re-read, re-apply your change to the CURRENT text, retry, and after "
            "two or three conflicts stop and tell the user. A write may come back "
            "as status=proposed: that is normal, a human reviews it."
        ),
    )

    @mcp.tool()
    def list_docs(prefix: str = "") -> dict:
        """List the brain's documents, with each one's write rung."""
        docs = svc.brain.list_docs(prefix)
        return {"count": len(docs), "docs": [{"path": d, "rung": svc.rung(d)} for d in docs]}

    @mcp.tool()
    def read_doc(path: str) -> dict:
        """Read a document: text, hash, owner, last_verified, per-section hashes
        and the write rung. Keep the hash: every write needs it."""
        return svc.read(path)

    @mcp.tool()
    def write_doc(path: str, new_text: str, base_hash: str | None, rationale: str = "") -> dict:
        """Replace a whole document. base_hash = the hash you read (null to
        create a new document)."""
        return svc.edit("write", path, rationale, new_text=new_text, base_hash=base_hash)

    @mcp.tool()
    def replace_section(path: str, section_id: str, new_text: str,
                        base_section_hash: str, rationale: str = "") -> dict:
        """Replace one section (heading line included). Only that section's hash
        is compared, so edits elsewhere in the document don't conflict."""
        return svc.edit("replace_section", path, rationale, section_id=section_id,
                        new_text=new_text, base_section_hash=base_section_hash)

    @mcp.tool()
    def replace_exact(path: str, old_text: str, new_text: str, base_hash: str,
                      rationale: str = "") -> dict:
        """Replace text that must occur exactly once, in a document whose hash
        must still be base_hash."""
        return svc.edit("replace_exact", path, rationale, old_text=old_text,
                        new_text=new_text, base_hash=base_hash)

    @mcp.tool()
    def append_entry(path: str, text: str, rationale: str = "") -> dict:
        """Append a dated entry (logs, journals, decision logs). Appends don't
        conflict with each other, so no hash is needed."""
        return svc.edit("append_entry", path, rationale, text=text)

    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
