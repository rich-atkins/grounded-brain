"""grounded-brain: hash-checked writes for a shared markdown brain.

A team's agents read the same documents and write back what they learn. Every
write carries the hash of what was read, and the check and the write happen in
one locked step, so no writer silently replaces a change it never saw. What a
write becomes (refused, a proposal, or a direct write) is set per document class
in a reviewed policy file.
"""

__version__ = "0.1.0"
