"""Split a document's text into pieces that each say one thing, and remember where they sit.

A whole document embedded as one vector is an average of everything in it, so a question
about page 12 matches nothing well. Pieces of ~800 tokens, cut at the document's own
boundaries (headings, then paragraphs, then sentences), match the question they answer.
Each piece carries its heading path ("Pricing > Enterprise"), which is both what the
answer cites and words the keyword half of the search can match.

Consecutive pieces overlap a little, so a fact that straddles a cut is whole in one of them.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

#: Rough tokens for sizing - 4 characters each is close enough for English and Hinglish,
#: and the cut points matter far more than the exact count.
CHARS_PER_TOKEN = 4
TARGET_TOKENS = 800
MAX_TOKENS = 1000
OVERLAP_TOKENS = 100

_MD_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_NUMBERED_HEADING = re.compile(r"^\s*(\d+(\.\d+)*)[.)]?\s+[A-Z][^.!?]{0,80}$")
_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    section: str
    content: str
    token_count: int
    content_hash: str


def tokens(text: str) -> int:
    return max(1, len(text) // CHARS_PER_TOKEN)


def content_hash(text: str) -> str:
    """Identity of a piece's words, whitespace-insensitive, so a reformatted upload with
    the same text reuses every embedding."""
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()


def _heading(line: str) -> tuple[int, str] | None:
    """(level, title) when a line is a heading, else None. Markdown headings, numbered
    headings ("2.1 Pricing"), and short ALL-CAPS lines, which is how PDFs and slides
    come out of text extraction."""
    s = line.strip()
    if not s or len(s) > 120:
        return None
    m = _MD_HEADING.match(s)
    if m:
        return len(m.group(1)), m.group(2).strip()
    m = _NUMBERED_HEADING.match(s)
    if m:
        return m.group(1).count(".") + 1, s
    letters = [c for c in s if c.isalpha()]
    if 3 <= len(letters) and len(s.split()) <= 10 and all(c.isupper() for c in letters):
        return 1, s.title()
    return None


def _blocks(text: str) -> list[tuple[str, str]]:
    """(section path, paragraph) pairs, in order."""
    path: list[tuple[int, str]] = []
    out: list[tuple[str, str]] = []
    para: list[str] = []

    def flush():
        if para:
            body = " ".join(" ".join(para).split())
            if body:
                out.append((" > ".join(t for _l, t in path), body))
            para.clear()

    for line in (text or "").replace("\r\n", "\n").split("\n"):
        h = _heading(line)
        if h:
            flush()
            level, title = h
            path[:] = [p for p in path if p[0] < level] + [(level, title)]
        elif not line.strip():
            flush()
        else:
            para.append(line.strip())
    flush()
    return out


def _split_long(body: str) -> list[str]:
    """A paragraph longer than a piece, cut at sentence ends (or hard, as a last resort)."""
    limit = MAX_TOKENS * CHARS_PER_TOKEN
    if len(body) <= limit:
        return [body]
    parts, cur = [], ""
    for sent in _SENTENCE_END.split(body):
        if cur and len(cur) + len(sent) + 1 > limit:
            parts.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}".strip()
        while len(cur) > limit:
            parts.append(cur[:limit])
            cur = cur[limit:]
    if cur:
        parts.append(cur)
    return parts


def chunk(text: str) -> list[Chunk]:
    target = TARGET_TOKENS * CHARS_PER_TOKEN
    overlap = OVERLAP_TOKENS * CHARS_PER_TOKEN
    pieces: list[tuple[str, str]] = []
    cur_section, cur = "", ""

    for section, body in _blocks(text):
        for part in _split_long(body):
            # A new section starts a new piece, so a piece never mixes two topics.
            if cur and (section != cur_section or len(cur) + len(part) + 2 > target):
                pieces.append((cur_section, cur))
                tail = cur[-overlap:] if section == cur_section else ""
                cur = (tail.split(" ", 1)[-1] + "\n\n" if tail else "")
            cur_section = section
            cur = f"{cur}{part}" if not cur else f"{cur}\n\n{part}"
    if cur.strip():
        pieces.append((cur_section, cur))

    return [Chunk(ordinal=i, section=s, content=c.strip(), token_count=tokens(c),
                  content_hash=content_hash(c))
            for i, (s, c) in enumerate(pieces) if c.strip()]
