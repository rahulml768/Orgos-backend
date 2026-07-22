"""
Markdown → Slack mrkdwn.

Alex writes Markdown - that's what the web chat renders and what every model reaches for
by habit. Slack's mrkdwn only looks similar: bold is one asterisk, not two; there are no
headings; there are no tables. Posting Markdown straight into Slack shows the user literal
`**asterisks**` and `## hashes`, which reads as broken rather than as emphasis.

Prompting the model to write mrkdwn helps but can't be relied on - Markdown is too deep a
reflex, and one slip is visible in a channel. This converts at the boundary instead, so
correctness doesn't depend on the model remembering.

Slack-specific by nature: it lives beside the Slack adapter because each platform has its
own dialect, and this is Slack's.
"""

from __future__ import annotations

import re

_LINK_RE = re.compile(r"\[([^\]]+)\]\(\s*(https?://[^)\s]+)\s*\)")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*(https?://[^)\s]+)\s*\)")
_BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.DOTALL)
_BOLD_UNDERSCORE_RE = re.compile(r"__(?=\S)(.+?)(?<=\S)__", re.DOTALL)
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_BULLET_RE = re.compile(r"^(\s*)[-*+][ \t]+(?=\S)")
_RULE_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_SEP_CELL_RE = re.compile(r"^:?-{1,}:?$")


def to_mrkdwn(text: str) -> str:
    """Convert a Markdown message to Slack mrkdwn. Content inside fenced code blocks is
    passed through untouched - that's the one place the raw characters are the point."""
    if not text:
        return ""
    out: list[str] = []
    for block, is_code in _split_fences(text):
        out.append(block if is_code else _convert(block))
    return "".join(out)


def _split_fences(text: str) -> list[tuple[str, bool]]:
    """Split into (chunk, is_code) runs on ``` fences, keeping the fences with the code."""
    parts = text.split("```")
    # Fences alternate: even chunks are prose, odd chunks are code. An unterminated fence
    # leaves a trailing odd chunk, which we still treat as code - that's what Slack does.
    return [
        (f"```{p}```" if i % 2 else p, bool(i % 2))
        for i, p in enumerate(parts)
    ]


def _convert(text: str) -> str:
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        rows = _table_at(lines, i)
        if rows:
            out.extend(_render_table(rows))
            i += len(rows)
            continue
        out.append(_convert_line(lines[i]))
        i += 1
    return "\n".join(out)


def _convert_line(line: str) -> str:
    if _RULE_RE.match(line):
        return "──────────"
    heading = _HEADING_RE.match(line)
    if heading:
        # Slack has no headings. Bold is the only emphasis that reads as a section label -
        # so drop any emphasis inside it: the heading is already bold, and a nested
        # asterisk closes the outer span early and mangles the whole line.
        inner = _inline(heading.group(2)).replace("*", "").strip()
        return f"*{inner}*" if inner else ""
    line = _BULLET_RE.sub(r"\1•   ", line)
    return _inline(line)


def _inline(text: str) -> str:
    # Links before bold: link text can itself contain **bold**, and rewriting the brackets
    # first keeps the two from interleaving.
    text = _IMAGE_RE.sub(lambda m: f"<{m.group(2)}|{m.group(1) or 'image'}>", text)
    text = _LINK_RE.sub(lambda m: f"<{m.group(2)}|{m.group(1)}>", text)
    text = _BOLD_RE.sub(r"*\1*", text)
    text = _BOLD_UNDERSCORE_RE.sub(r"*\1*", text)
    return text


# ── Tables ────────────────────────────────────────────────────────────────────
# Slack has no table support at all. A Markdown table posted as-is wraps into unreadable
# noise, so we pad the cells and put it in a code block: monospace is the only way Slack
# will hold columns in line, and an aligned grid is what the reader wanted anyway.

def _is_row(line: str) -> bool:
    s = line.strip()
    return s.startswith("|") and s.count("|") >= 2


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _is_separator(line: str) -> bool:
    cells = _cells(line)
    return bool(cells) and all(_SEP_CELL_RE.match(c) for c in cells if c != "")


def _table_at(lines: list[str], i: int) -> list[str]:
    """The table starting at line i, or []. A table is a row followed by a separator -
    requiring the separator is what stops a stray pipe from swallowing prose."""
    if not (_is_row(lines[i]) and i + 1 < len(lines) and _is_separator(lines[i + 1])):
        return []
    end = i + 2
    while end < len(lines) and _is_row(lines[end]):
        end += 1
    return lines[i:end]


_EMPH_STAR_RE = re.compile(r"\*{1,2}(?=\S)(.+?)(?<=\S)\*{1,2}")
_EMPH_USCORE_RE = re.compile(r"(?<!\w)_{1,2}(?=\S)(.+?)(?<=\S)_{1,2}(?!\w)")


def _table_cell(text: str) -> str:
    """Clean a cell for the monospace table block. Slack renders NOTHING inside a code
    block, so emphasis markers must be stripped, not converted - otherwise *asterisks*
    show literally - and a link has to become plain text, since it can't be clickable
    there anyway."""
    text = _IMAGE_RE.sub(lambda m: m.group(1) or "image", text)
    text = _LINK_RE.sub(lambda m: m.group(1), text)
    text = _EMPH_STAR_RE.sub(r"\1", text)
    text = _EMPH_USCORE_RE.sub(r"\1", text)
    return text.strip()


def _render_table(rows: list[str]) -> list[str]:
    grid = [_cells(r) for r in rows if not _is_separator(r)]
    grid = [[_table_cell(c) for c in row] for row in grid]
    if not grid:
        return []
    cols = max(len(r) for r in grid)
    grid = [r + [""] * (cols - len(r)) for r in grid]
    widths = [max(len(r[c]) for r in grid) for c in range(cols)]

    def line(cells: list[str]) -> str:
        return "  ".join(c.ljust(widths[i]) for i, c in enumerate(cells)).rstrip()

    body = [line(grid[0]), "  ".join("─" * w for w in widths)]
    body += [line(r) for r in grid[1:]]
    return ["```", *body, "```"]
