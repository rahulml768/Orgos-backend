"""Markdown → WhatsApp.

Alex writes Markdown, because that is what the web chat renders and what every model
reaches for by habit. WhatsApp's formatting only rhymes with it: bold is *one* asterisk,
italic is _underscores_, strikethrough is ~tildes~, and there are no headings, no tables and
no links-with-text at all. Posting Markdown straight through shows a founder literal
`**asterisks**` and `## hashes`, which reads as broken software rather than as emphasis.

Close enough to Slack's dialect to be tempting to share, and different enough that sharing
would be wrong: Slack renders `<url|text>` links and WhatsApp has no link syntax whatsoever,
so a link has to become plain "text: url" here or the address disappears entirely.
"""

from __future__ import annotations

import re

_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*(https?://[^)\s]+)\s*\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(\s*(https?://[^)\s]+)\s*\)")
_BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.DOTALL)
_BOLD_UNDERSCORE_RE = re.compile(r"__(?=\S)(.+?)(?<=\S)__", re.DOTALL)
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_BULLET_RE = re.compile(r"^(\s*)[-*+][ \t]+(?=\S)")
_RULE_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")

#: WhatsApp rejects a body over 4096 characters outright. Chunks are cut below that so the
#: continuation marker fits without pushing the message back over the line.
MAX_BODY = 3900


def to_whatsapp(text: str) -> str:
    """Convert a Markdown message to WhatsApp's formatting. Fenced code is passed through
    untouched - inside a fence the raw characters are the point."""
    if not text:
        return ""
    out: list[str] = []
    for block, is_code in _split_fences(text):
        out.append(block if is_code else _convert(block))
    return "".join(out)


def split_for_whatsapp(text: str, limit: int = MAX_BODY) -> list[str]:
    """Break a long message into sendable pieces, on paragraph or line boundaries where
    possible. A hard cut mid-sentence is the last resort, not the first."""
    body = (text or "").strip()
    if not body:
        return []
    if len(body) <= limit:
        return [body]

    chunks: list[str] = []
    rest = body
    while len(rest) > limit:
        window = rest[:limit]
        # Prefer a paragraph break, then a line break, then a sentence end. Only cut
        # blind if none of them appear in the back half of the window - a break found at
        # character 40 of 3900 would make a chunk almost entirely empty.
        cut = -1
        for sep in ("\n\n", "\n", ". "):
            found = window.rfind(sep)
            if found > limit // 2:
                cut = found + len(sep)
                break
        if cut <= 0:
            cut = limit
        chunks.append(rest[:cut].strip())
        rest = rest[cut:].lstrip()
    if rest:
        chunks.append(rest)
    return [c for c in chunks if c]


def _split_fences(text: str) -> list[tuple[str, bool]]:
    parts = text.split("```")
    out: list[tuple[str, bool]] = []
    for i, part in enumerate(parts):
        is_code = i % 2 == 1
        if is_code:
            out.append(("```" + part + "```", True))
        else:
            out.append((part, False))
    return out


def _convert(text: str) -> str:
    # Images have no inline form here, and an alt-text-only line is a dead end for the
    # reader. Both become the address, which they can at least open.
    text = _IMAGE_RE.sub(lambda m: (m.group(1) + ": " if m.group(1) else "") + m.group(2), text)
    # WhatsApp has no link markup at all - the URL has to survive as itself.
    text = _LINK_RE.sub(lambda m: f"{m.group(1)}: {m.group(2)}", text)
    text = _BOLD_RE.sub(r"*\1*", text)
    text = _BOLD_UNDERSCORE_RE.sub(r"*\1*", text)

    lines: list[str] = []
    for line in text.split("\n"):
        if _RULE_RE.match(line):
            lines.append("---")
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            # No headings exist here, so a heading becomes what it was trying to be:
            # emphasis on its own line.
            lines.append(f"*{heading.group(2).strip()}*")
            continue
        # `*` as a bullet would be read as an unclosed bold marker.
        lines.append(_BULLET_RE.sub(r"\1• ", line))
    return "\n".join(lines)
