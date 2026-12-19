"""grounded-brain command line: run the server, and let a human review proposals.

    grounded-brain serve                      # stdio MCP server
    grounded-brain proposals list
    grounded-brain proposals show <id>        # the diff against the current text
    grounded-brain proposals apply <id>       # hash-checked; a moved doc marks it stale
    grounded-brain proposals reject <id> [reason]

Root and policy come from GROUNDED_BRAIN_ROOT / GROUNDED_BRAIN_POLICY, or --root.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .service import Service


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="grounded-brain")
    ap.add_argument("--root", help="brain root (default: $GROUNDED_BRAIN_ROOT or ./demo_vault)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the MCP server on stdio")
    pr = sub.add_parser("proposals", help="review proposed changes")
    pr_sub = pr.add_subparsers(dest="action", required=True)
    pr_sub.add_parser("list")
    for name in ("show", "apply"):
        pr_sub.add_parser(name).add_argument("id")
    rj = pr_sub.add_parser("reject")
    rj.add_argument("id")
    rj.add_argument("reason", nargs="?", default="")
    args = ap.parse_args(argv)

    if args.root:
        os.environ["GROUNDED_BRAIN_ROOT"] = args.root
    if args.cmd == "serve":
        from .server import main as serve
        serve()
        return 0

    os.environ.setdefault("GROUNDED_BRAIN_ACTOR", os.environ.get("USER", "human"))
    svc = Service.from_env()
    p = svc.proposals
    if args.action == "list":
        for r in p.list():
            print(f"{r['id']}  {r['op']:<15} {r['path']:<40} {r['actor']}  {r['rationale'][:50]}")
        return 0
    if args.action == "show":
        r = p.get(args.id)
        print(f"# {r['id']} {r['status']} {r['op']} {r['path']} by {r['actor']}")
        if r["rationale"]:
            print(f"# why: {r['rationale']}")
        print(p.diff(args.id))
        return 0
    if args.action == "apply":
        res = p.apply(args.id, applied_by=svc.brain.actor)
        print(json.dumps(res))
        return 0 if res["status"] == "applied" else 2
    if args.action == "reject":
        print(json.dumps(p.reject(args.id, args.reason)))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
