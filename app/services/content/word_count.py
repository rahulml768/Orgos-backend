"""Words counted the way a person counts them, and the length a request asks for."""

from __future__ import annotations

import re


# Word-count enforcement. The brief's word_count was only ever a prompt hint - nothing
# measured the result, so a "1000-word" article shipped at 629 words and was still
# reported as ~1000. Count for real, expand what's short, and report the true number.
_WORDISH = re.compile(r"[A-Za-z0-9]")


_MD_LINE_PREFIX = re.compile(r"^\s{0,3}(#{1,6}\s+|[-*•]\s+|>\s+)", re.MULTILINE)


def count_words(text: str) -> int:
    """Words the way a person (or Word/Docs) counts them: whitespace-separated tokens
    containing at least one letter or digit, ignoring markdown heading/bullet markers."""
    if not text:
        return 0
    cleaned = _MD_LINE_PREFIX.sub("", text)
    return sum(1 for tok in cleaned.split() if _WORDISH.search(tok))


def parse_target_words(value) -> int | None:
    """'1200' / '~1000 words' / 1500 -> int. None when no number is present."""
    if value is None:
        return None
    m = re.search(r"\d{2,5}", str(value))
    return int(m.group()) if m else None


# "write 1000 words", "a 1,200-word article", "~800 word page"
_TASK_WORDS_RE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d{2,5})\s*[-–—]?\s*word", re.IGNORECASE)


def words_from_task(task: str | None) -> int | None:
    """Pull the requested length out of the delegated task text.

    `word_count` is an OPTIONAL tool arg and the model routinely omits it - the user's
    "1000 words" arrives in the task string instead, the arg comes through as None, and
    the length silently degrades back into a suggestion (a 1000-word brief shipped at
    476). If the brief says a number, that number is the target whether or not the model
    bothered to fill the field.
    """
    if not task:
        return None
    m = _TASK_WORDS_RE.search(task)
    return int(m.group(1).replace(",", "")) if m else None
