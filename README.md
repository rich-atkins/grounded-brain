# grounded-brain

**A shared markdown brain for a team and its agents, where every write must prove nothing changed since it was read.**

Give each engineer's agent the same folder of team context (architecture, runbooks, decisions, a log) and they will all want to write back what they learn. Two of them will read the same runbook, both edit it, and the second save will silently replace the first. Nobody gets an error. The change just isn't there any more. This is the *lost update*, and an MCP server in front of the folder does not fix it: stdio MCP starts one server process per client, so three engineers means three processes writing the same files.

grounded-brain fixes it the way HTTP did ([`If-Match`](https://www.rfc-editor.org/rfc/rfc9110#name-if-match), RFC 9110) and databases did before that (optimistic concurrency control, Kung and Robinson, 1981):

1. **Read returns a hash** of exactly the version you read, for the document and for each section.
2. **Every write carries that hash back.** The server re-reads, compares and writes **in one locked step**. If the document moved, the write is refused with `status: conflict`, the current hash and the current text, so the agent can re-apply its change to what is actually there.
3. **What a write becomes is set per document class** in a reviewed policy file: refused, a proposal a human applies, append-only, or a direct write.

It is the write-side sibling of [grounded-mcp](https://github.com/rich-atkins/grounded-mcp), which stays read-only. Both use the same hash spec, [`grounded-hash/1`](docs/hash-spec.md), so a hash read from grounded-mcp v0.4+ is a valid `base_hash` here.

## The scorecard

Every slice is a hard zero. The race slice runs eight writers, fifty writes each, against one document, with the lock and then with it deliberately removed:

```
slice        checks  fail
race              4     0
              threads: locked lost 0/400, unlocked lost 298/400
              processes: locked lost 0/400, unlocked lost 296/400
conflict         10     0
sections          7     0
policy           11     0
proposals         8     0
paths            26     0
EVAL GATE: PASS
```

The unlocked run uses the same hash check and the same atomic rename. The only difference is a gap between checking and writing. In that gap, between about two thirds and three quarters of acknowledged writes vanish in our runs. If the sabotage run ever loses nothing, the gate fails, because the race test could no longer see the bug it exists to catch. Exact numbers vary by machine; the locked run is always 0.

Each of the other slices also has a test that breaks the guarantee it guards (no hash check, a whole-document check on section edits, a fail-open policy, proposals that write directly, no path checks) and requires the slice to go red.

## Quick start

```bash
git clone https://github.com/rich-atkins/grounded-brain && cd grounded-brain
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q && python evals/run_evals.py
```

Add it to Claude Code (each engineer runs their own; the file lock covers all of them):

```bash
claude mcp add grounded-brain \
  -e GROUNDED_BRAIN_ROOT=/path/to/team-brain \
  -e GROUNDED_BRAIN_ACTOR=priya \
  -- /path/to/grounded-brain/.venv/bin/grounded-brain serve
```

## Tools

| Tool | What it does |
|---|---|
| `list_docs(prefix)` | Documents and each one's write rung. |
| `read_doc(path)` | Text, `hash`, `owner`, `last_verified`, per-section `section_id` + `hash`, and the rung. |
| `write_doc(path, new_text, base_hash)` | Replace a whole document. `base_hash: null` creates one, and is a conflict if it already exists. |
| `replace_section(path, section_id, new_text, base_section_hash)` | Replace one section. Only that section's hash is compared, so edits to other sections don't conflict. |
| `replace_exact(path, old_text, new_text, base_hash)` | Replace text that must occur exactly once. |
| `append_entry(path, text)` | Append a marked, dated entry. Appends don't conflict with each other, so no hash is needed. |

Every write takes an optional `rationale`, which travels with a proposal to the human who reviews it. A conflict answer includes a hint the agent can follow: re-read, re-apply the change to the current text, retry, and after two or three conflicts hand it to a human.

## The write ladder

`.grounded-brain/policy.yaml` in the brain root. First matching rule wins; a path no rule matches is `read_only`.

```yaml
rules:
  - {path: "decisions/**", rung: read_only}     # ADRs change by human review only
  - {path: "journal/**",   rung: append_only}   # entries land; edits are proposals
  - {path: "runbooks/**",  rung: direct}        # earned: hash-checked writes land directly
  - {path: "context/**",   rung: propose}       # a human applies the change
```

| Rung | A write becomes |
|---|---|
| `read_only` | refused |
| `propose` | a proposal in `.grounded-brain/proposals/`; the brain is untouched |
| `append_only` | `append_entry` lands directly; any other edit is a proposal |
| `direct` | a hash-checked write |

A document class moves up the ladder on its track record, by a human editing the policy. No tool can: the `.grounded-brain/` folder is hidden, and hidden paths are never writable. A missing, empty or malformed policy stops the server rather than defaulting to anything.

Review proposals from the command line:

```bash
grounded-brain proposals list
grounded-brain proposals show <id>     # a diff against the current text
grounded-brain proposals apply <id>    # hash-checked: if the doc moved, it goes stale instead
grounded-brain proposals reject <id> "reason"
```

Every write, conflict, refusal and proposal is appended to `.grounded-brain/audit.jsonl` with the actor, the time and the before and after hashes.

## Why both a hash and a lock

They solve different problems, and you need both.

- **The lock** stops two writers interleaving between the check and the write. It is a per-document thread lock plus an exclusive `fcntl.flock` on a per-document lock file, so it holds across server processes. The write itself goes to a temp file and is swapped in with `os.replace`, so a reader sees the old version or the new one, never half of each.
- **The hash** stops a writer whose read is stale, whatever the timing. An agent that read the runbook an hour ago holds no lock; its hash is the only thing that says it is out of date.

A lock without a hash happily applies the stale write. A hash without a lock passes the check and then loses the race, which is what the sabotage run measures.

## Hashing

`grounded-hash/1`: line endings and trailing whitespace are normalised away, then SHA-256. An editor re-saving a file doesn't change its hash, so it can't cause a false conflict; every real edit does, frontmatter included. Sections split at ATX headings, and frontmatter belongs to no section, so changing a document's `last_verified` doesn't block someone editing its body. The spec and its test vectors are shared with grounded-mcp and tested in both repositories.

## Honest boundaries

- **POSIX only.** The cross-process lock is `fcntl.flock`; Windows isn't supported in v0.1.
- **One machine, one filesystem.** `flock` is not reliable over NFS or a synced folder. Several engineers on several laptops need the brain on one host (one server reached over the network) or a git-based flow; this is the single-host building block.
- **Writes outside the server aren't covered.** A human editing a file in their editor doesn't take the lock. The hash still catches it at the agent's next write, but two non-server writers can still lose each other's changes.
- **The actor is declared, not authenticated.** Over stdio, `GROUNDED_BRAIN_ACTOR` is whatever the process was started with. The audit log records it; it doesn't prove it.
- **A conflict is detected, not resolved.** The server hands back the current text. Merging is the agent's job, or a human's.
- **Paths must match the names on disk exactly.** On a case-insensitive filesystem `Runbooks/deploy.md` and `runbooks/deploy.md` are the same file, so the mismatched spelling is refused: it would otherwise match a different policy rule and take a different lock. Symlinks anywhere in a path are refused for the same reason.
- **Line endings are rewritten as `\n`.** A CRLF file comes back LF after its first write through the server. The hash doesn't change, by design, but your diff tool will notice.
- **Section splitting** treats a heading-like line inside a code fence as a heading (a known limit of `grounded-hash/1`, shared with grounded-mcp).

## Layout

```
src/grounded_brain/
  hashing.py     grounded-hash/1 and section splitting
  paths.py       untrusted path -> safe path inside the brain, or refused
  policy.py      the write ladder, fail-closed
  store.py       read, and check-and-write in one critical section; audit log
  proposals.py   create, diff, apply (hash-checked), reject
  service.py     one entry point for every write: policy -> rung -> outcome
  server.py      the MCP tools
  cli.py         serve, and proposal review
evals/           race.py and the gate (run_evals.py)
demo_vault/      a fictional team brain with a policy
docs/            hash-spec.md, wiki/ (release notes)
```

## Licence

MIT
