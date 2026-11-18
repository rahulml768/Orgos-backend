"""A table where the material is tabular: the rule the writer follows, and the code that holds a
table to its form - a broken one shows its pipes on the page."""

from __future__ import annotations

import re

#: Tables an article may hold.
MOST = 1

BRIEF = (
    "A TABLE where the material sets out options side by side, steps that each have an owner, or what "
    "to check at each stage: one markdown table with a header row, 2 to 4 columns and 3 to 7 rows, after "
    "a sentence that says what it shows. Its cells say what the material says, a few words each, with no "
    "figure, price, duration or name the material does not give. One at most; none when nothing in the "
    "material is tabular, and never a table of the company's features.\n")

_DIVIDER = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")


def blocks(md: str) -> list[list[str]]:
    """Each table as its lines: a run of lines that start with a pipe, outside code."""
    found, run, fenced = [], [], False
    for line in (md or "").split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if not fenced and line.lstrip().startswith("|"):
            run.append(line.strip())
            continue
        if run:
            found.append(run)
            run = []
    if run:
        found.append(run)
    return found


def _cells(line: str) -> int:
    return len(line.strip().strip("|").split("|"))


def faults(md: str) -> list[str]:
    """What is wrong with the article's tables, as fixes; [] when they are whole and few enough."""
    found = blocks(md)
    out = []
    if len(found) > MOST:
        out.append(f"The article has {len(found)} tables; keep the {MOST} that helps the reader most "
                   "and write the rest as prose.")
    for rows in found:
        start = rows[0][:80]
        if len(rows) < 3 or not _DIVIDER.match(rows[1]):
            out.append(f'The table starting "{start}" is not a complete markdown table: it needs its '
                       "header row, the |---| line under it and at least one row.")
        elif any(_cells(r) != _cells(rows[0]) for r in rows[2:]):
            out.append(f'The table starting "{start}" has rows with a different number of cells from '
                       f"its header; give every row {_cells(rows[0])} cells.")
    return out
