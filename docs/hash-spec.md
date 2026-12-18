# grounded-hash/1

The content hash used by [grounded-mcp](https://github.com/rich-atkins/grounded-mcp) (on every read, from v0.4) and [grounded-brain](https://github.com/rich-atkins/grounded-brain) (as the `base_hash` a write must match). A hash read from one is valid in the other. Both repositories test against the same vectors in `tests/hash_vectors.json`; if you implement the spec elsewhere, test against them too.

## Text hash

1. Decode the file as UTF-8.
2. Replace every `\r\n`, then every remaining `\r`, with `\n`.
3. Split on `\n`. Remove trailing whitespace (spaces, tabs and other Unicode whitespace, as Python's `str.rstrip()`) from every line.
4. Join with `\n`. Remove any trailing `\n` characters. Leading blank lines are kept.
5. Hash the UTF-8 bytes with SHA-256 and write the result as `sha256:` followed by 64 lowercase hex digits.

The empty string hashes to `sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.

Why normalise at all: a file re-saved by an editor that changes line endings, or strips trailing spaces, has not been edited. Treating it as edited would make every such save a false conflict.

## Note hash

The text hash of the whole file, frontmatter included. Changing a note's owner or review date is an edit.

## Section hash

Line endings are normalised first (as in step 2 above), then the frontmatter block is removed. The body is split into lines on `\n` only: U+2028, form feed and other characters some libraries treat as line breaks are not. It is then split into sections at ATX headings: lines matching `^#{1,6}\s+`. Text before the first heading is the preamble section. Each section's text runs from its heading line (inclusive) to the line before the next heading, with leading and trailing blank lines removed. The section hash is the text hash of that text. Frontmatter is not part of any section, so a frontmatter-only edit changes the note hash and no section hash.

A section's id is the note path plus `#` and a slug of the heading text (lowercased, punctuation removed, spaces to hyphens); the preamble's id is the bare path. Two headings with the same text give two sections with the same id. A reader may return both; a writer must refuse an edit addressed to an ambiguous id rather than guess which one was meant.

The edge cases are in `split_vectors` in the test vectors.

Known limitation of /1: a line inside a fenced code block that looks like a heading starts a new section. Both implementations agree on this, which is what matters for conflict detection; a future /2 may treat fences properly.

## What a hash is for

A hash identifies exactly which version of a document you read. It is not a lock. A writer that sends the hash it read lets the server refuse the write if the document has changed since, which is optimistic concurrency control, as with HTTP's `If-Match`. Making that check safe needs the check and the write to happen in one atomic step on the server; that is grounded-brain's job, not this spec's.
