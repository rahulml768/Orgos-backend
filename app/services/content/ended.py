"""Copy that has ended: a refusal saved as a post, and a date that has passed.

Old drafts are handed to writers as what is already written, and the company's fact sheet as what is
true. Both carried a promotion whose deadline had passed ("extra 15% off if you order by Oct 5", read
in November) and a holding reply that is not a post at all ("I don't have a confirmed price I can quote
here - I'll check and come back"); the writers took both as current, and the next posts repeated them.
"""

from __future__ import annotations

import re
from datetime import date

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_MONTH = r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_DATE = re.compile(
    rf"\b(?:(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH}\.?(?:,?\s+(\d{{4}}))?"
    rf"|{_MONTH}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?)\b", re.I)
#: A month and day with no year that is this far behind today is next year's, not this year's.
_A_YEAR_ON = 150


def _today() -> date:
    return date.today()


def passed_dates(text: str, today: date | None = None) -> list[str]:
    """The month-and-day dates in `text` that have passed, as written."""
    today = today or _today()
    out = []
    for m in _DATE.finditer(text or ""):
        day = int(m.group(1) or m.group(5))
        month = _MONTHS[(m.group(2) or m.group(4))[:3].lower()]
        year = m.group(3) or m.group(6)
        try:
            when = date(int(year) if year else today.year, month, day)
        except ValueError:
            continue
        ended = when < today if year else (when < today and (today - when).days <= _A_YEAR_ON)
        if ended:
            out.append(m.group(0))
    return out


def is_refusal(text: str) -> bool:
    """One of our own holding replies, which is not copy."""
    from app.agents.marketing.reply_claims import is_holding_line
    return is_holding_line(text)


def without_ended(text: str, today: date | None = None) -> str:
    """`text` without the sentences that name a date that has passed."""
    sentences = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    return " ".join(s for s in sentences if s and not passed_dates(s, today)).strip()


def current_lines(text: str, today: date | None = None) -> str:
    """A fact sheet without its lines that name a date that has passed - an offer or event that has ended."""
    return "\n".join(line for line in (text or "").splitlines() if not passed_dates(line, today))
