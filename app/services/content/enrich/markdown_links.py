"""Markdown links in an article: reading them, putting one on an exact phrase of the prose, and
taking out the ones that point at an address nobody gave the writer."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")


def host(url: str) -> str:
    """The site an address is on, without "www.": two spellings of one site are one site."""
    text = str(url or "").strip()
    return (urlsplit(text if "://" in text else "https://" + text).hostname or "").lower().removeprefix("www.")


def key(url: str) -> str:
    """One address however it is written: no fragment, no trailing slash, any case."""
    return str(url or "").split("#", 1)[0].rstrip("/").lower()


def links(md: str) -> list[tuple[str, str]]:
    """(words, address) for every link, in order."""
    return LINK.findall(md or "")


def plain(md: str) -> str:
    """The text with every link reduced to its words."""
    return LINK.sub(r"\1", md or "")


def unlink(md: str, keep) -> tuple[str, list[str]]:
    """(text, removed): every link whose address `keep(url)` refuses becomes its words alone."""
    removed: list[str] = []

    def swap(m: re.Match) -> str:
        if keep(m.group(2)):
            return m.group(0)
        removed.append(m.group(2))
        return m.group(1)

    return LINK.sub(swap, md or ""), removed


def _prose(line: str) -> bool:
    """A line of running text: not a heading, a table row, a quote or a code fence."""
    s = line.lstrip()
    return bool(s) and not s.startswith(("#", "|", ">", "```"))


def _paragraph(lines: list[str], i: int) -> str:
    start, end = i, i
    while start > 0 and lines[start - 1].strip():
        start -= 1
    while end + 1 < len(lines) and lines[end + 1].strip():
        end += 1
    return " ".join(lines[start:end + 1])


def place(md: str, anchor: str, url: str) -> tuple[str, str] | None:
    """(text, paragraph): the first use of `anchor` in the prose made a link to `url`, and the
    paragraph that holds it. None when those words are not in the prose as written, or are only in
    a heading, a table, a link already there or a bold run."""
    words = " ".join(str(anchor or "").split())
    if len(words.split()) < 2 or any(c in words for c in "*[]()`"):
        return None
    pattern = re.compile(r"(?<![\w-])" + r"\s+".join(map(re.escape, words.split())) + r"(?![\w-])", re.IGNORECASE)
    lines = (md or "").split("\n")
    fenced = False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or not _prose(line):
            continue
        taken = [m.span() for m in LINK.finditer(line)]
        for m in pattern.finditer(line):
            a, b = m.span()
            # Inside bold, the link's own brackets would show: the chat renders bold first.
            if any(a < end and b > start for start, end in taken) or line[:a].count("**") % 2:
                continue
            lines[i] = f"{line[:a]}[{line[a:b]}]({url}){line[b:]}"
            return "\n".join(lines), _paragraph(lines, i)
    return None
