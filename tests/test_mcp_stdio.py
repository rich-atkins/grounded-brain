"""End to end over the real transport: a stdio MCP client reads, writes, and
hits a conflict, exactly as an agent would."""
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

DEMO = Path(__file__).parent.parent / "demo_vault"


def _text(result) -> dict:
    return json.loads("\n".join(getattr(c, "text", "") for c in result.content))


async def _scenario(root: Path) -> list[dict]:
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "grounded_brain.server"],
        env={**os.environ, "GROUNDED_BRAIN_ROOT": str(root), "GROUNDED_BRAIN_ACTOR": "agent-a"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            doc = _text(await session.call_tool("read_doc", {"path": "runbooks/deploy.md"}))
            first = _text(await session.call_tool("replace_exact", {
                "path": "runbooks/deploy.md", "old_text": "90 seconds", "new_text": "60 seconds",
                "base_hash": doc["hash"]}))
            stale = _text(await session.call_tool("replace_exact", {
                "path": "runbooks/deploy.md", "old_text": "30 minutes", "new_text": "15 minutes",
                "base_hash": doc["hash"]}))
            return [{"tools": sorted(tools)}, doc, first, stale]


def test_agent_round_trip(tmp_path):
    root = tmp_path / "brain"
    shutil.copytree(DEMO, root, ignore=shutil.ignore_patterns("audit.jsonl", "proposals", "locks"))
    tools, doc, first, stale = asyncio.run(_scenario(root))
    assert tools["tools"] == ["append_entry", "list_docs", "read_doc", "replace_exact",
                              "replace_section", "write_doc"]
    assert doc["rung"] == "direct"
    assert first["status"] == "written"
    assert stale["status"] == "conflict" and "60 seconds" in stale["current_text"]
    assert "60 seconds" in (root / "runbooks/deploy.md").read_text()
