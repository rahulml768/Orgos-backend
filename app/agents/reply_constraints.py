"""Recognise explicit whole-reply upper word limits before streaming the reply."""
import re


def reply_word_range(request: str) -> tuple[int, int] | None:
    text = request or ""
    if re.search(r"\b(each|per draft|per post|per message)\b", text, re.I):
        return None
    match = re.search(r"\b(\d+)\s*(?:to|[-–—])\s*(\d+)\s+words?\b", text, re.I)
    if match:
        low, high = map(int, match.groups())
        if 0 < low <= high:
            return low, high
    return None


def reply_word_limit(request: str) -> int | None:
    text = request or ""
    # Per-item limits belong to the structured deliverable, not the combined reply.
    if re.search(r"\b(each|per draft|per post|per message)\b", text, re.I):
        return None
    patterns = (
        r"\b(?:at most|no more than|maximum|max|under|within)\s+(\d+)[\s-]+words?\b",
        r"\b(\d+)[\s-]+words?[\s-]+(?:or[\s-]+shorter|ke\s+andar)\b",
    )
    bounds = [int(m.group(1)) for pattern in patterns
              for m in re.finditer(pattern, text, re.I) if int(m.group(1)) > 0]
    span = reply_word_range(text)
    if span:
        bounds.append(span[1])
    return min(bounds) if bounds else None
