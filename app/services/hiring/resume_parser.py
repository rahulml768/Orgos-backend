"""Turn résumé text into fields a recruiter can filter and sort on.

A résumé stored as one blob of text can be read by a model and by nobody else. It cannot
answer "who here has five years and knows Postgres", it cannot be sorted, and it cannot be
counted. Screening got the text; the board got nothing.

The split of labour here is the same one the rest of the hiring code uses:

  * **Structure is deterministic.** Dates, date ranges, emails, section headings and
    bullet lists are read with regular expressions. They are the same in every domain and
    they do not need a model - a parser that costs an LLM call per résumé also costs one
    per re-upload, and fails closed on a rate limit.
  * **Meaning is asked for once.** Which of those lines is an employer, which is a school,
    what the skills actually are - a model answers, on the text, in one call, returning
    JSON. There is no vocabulary of job titles or skill names in this file, because such a
    list only ever knows the industries somebody thought of.

Everything is best-effort and nothing is required. A résumé that parses badly leaves the
fields empty; it never invents an employer or rounds a career up. The raw text stays
exactly as it was - this is an addition, not a replacement.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

PARSER_VERSION = "1"

#: Below this there is no document to parse - a name and a phone number is not a résumé.
_MIN_TEXT = 120

#: Caps on what is stored. A parse that returns forty employers has misread a list of
#: clients, and storing it would make the board unreadable.
_MAX_JOBS = 12
_MAX_SCHOOLS = 6
_MAX_SKILLS = 40
_MAX_CERTS = 12
_MAX_LANGUAGES = 10

#: Four-digit years, in the range a working life can occupy. Rejects phone fragments and
#: postcodes without knowing anything about either.
_YEAR = re.compile(r"(?<!\d)(19[5-9]\d|20[0-4]\d)(?!\d)")

#: "2019 - 2024", "2019–present", "Jan 2019 to Mar 2021". The separator set is
#: punctuation and the two English words people type; the years do the real work.
_RANGE = re.compile(
    r"(?P<start>19[5-9]\d|20[0-4]\d)\s*(?:[-–—]|to|until)\s*"
    r"(?P<end>19[5-9]\d|20[0-4]\d|present|current|now|ongoing)",
    re.I,
)


def _clean(text: str) -> str:
    return re.sub(r"[ \t]+", " ", (text or "").replace("\r", "")).strip()


def date_ranges(text: str) -> list[tuple[int, int | None]]:
    """Every employment-shaped date range in the document.

    `None` for the end means it is still running - which is the difference between
    "worked there until 2021" and "works there now", and the thing a recruiter reads
    first. It is never filled in with the current year.
    """
    out: list[tuple[int, int | None]] = []
    now = datetime.now(timezone.utc).year
    for match in _RANGE.finditer(text or ""):
        try:
            start = int(match.group("start"))
        except (TypeError, ValueError):
            continue
        raw_end = (match.group("end") or "").lower()
        end = None if not raw_end.isdigit() else int(raw_end)
        if end is not None and (end < start or end > now + 1):
            continue
        if start > now + 1:
            continue
        out.append((start, end))
    return out


def total_experience_years(ranges: list[tuple[int, int | None]]) -> float | None:
    """Years of work, from the ranges, with overlaps counted once.

    Summing each job's length double-counts anyone who held two roles at once - a
    contractor, a founder with a day job - and inflates a career by years. The union of
    the intervals is the honest number. Returns None when nothing datable was found,
    because "no dates on the CV" is not "no experience".
    """
    if not ranges:
        return None
    now = datetime.now(timezone.utc).year
    spans = sorted((start, end if end is not None else now) for start, end in ranges)
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    total = sum(end - start for start, end in merged)
    return round(float(total), 1) if total > 0 else None


def _llm_fields(text: str) -> dict:
    """One model call for the parts that are meaning rather than shape.

    Returns {} on any failure. A résumé that does not parse must still be an application,
    so nothing here is allowed to raise into the apply path.
    """
    try:
        from app.agents.base import GROQ_TEMPERATURE_CHAT, llm

        resp = llm(
            [
                {"role": "system",
                 "content":
                     "Extract structured fields from this résumé. Return ONLY JSON:\n"
                     '{"current_title":"","employment_history":[{"title":"","employer":"",'
                     '"start":"","end":"","summary":""}],'
                     '"education":[{"qualification":"","institution":"","year":""}],'
                     '"skills":[""],"certifications":[""],"languages":[""]}\n'
                     "Copy values from the document; never infer, normalise or translate "
                     "them, and never fill a field the résumé does not state - leave it "
                     "empty. Skills are the ones this person claims, in their words, "
                     "whatever the field of work is. `end` is empty for a role they still "
                     "hold. Order employment most recent first."},
                {"role": "user", "content": text[:12000]},
            ],
            None,
            GROQ_TEMPERATURE_CHAT,
            max_tokens=1600,
        )
        raw = (resp.choices[0].message.content or "").strip()
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            return {}
        data = json.loads(raw[start:end + 1])
        return data if isinstance(data, dict) else {}
    except Exception as e:
        log.warning(f"résumé field extraction failed: {e}")
        return {}


def _str_list(values, cap: int) -> list[str]:
    out, seen = [], set()
    for value in values or []:
        text = str(value).strip()[:80]
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= cap:
            break
    return out


def _jobs(values) -> list[dict]:
    out = []
    for row in values or []:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()[:120]
        employer = str(row.get("employer") or "").strip()[:120]
        if not title and not employer:
            continue
        out.append({
            "title": title or None,
            "employer": employer or None,
            "start": str(row.get("start") or "").strip()[:20] or None,
            "end": str(row.get("end") or "").strip()[:20] or None,
            "summary": str(row.get("summary") or "").strip()[:300] or None,
        })
        if len(out) >= _MAX_JOBS:
            break
    return out


def _schools(values) -> list[dict]:
    out = []
    for row in values or []:
        if not isinstance(row, dict):
            continue
        qualification = str(row.get("qualification") or "").strip()[:120]
        institution = str(row.get("institution") or "").strip()[:120]
        if not qualification and not institution:
            continue
        out.append({
            "qualification": qualification or None,
            "institution": institution or None,
            "year": str(row.get("year") or "").strip()[:20] or None,
        })
        if len(out) >= _MAX_SCHOOLS:
            break
    return out


def parse_resume(text: str, *, use_llm: bool = True) -> dict | None:
    """Structured fields for one résumé, or None when there is nothing to parse.

    The two halves are recorded separately in the result: `total_experience_years` and
    the date ranges are arithmetic over the text and are true whatever the model did,
    while the named fields carry `by: "llm"` so a reader knows which is which.
    """
    body = _clean(text)
    if len(body) < _MIN_TEXT:
        return None

    ranges = date_ranges(body)
    parsed: dict = {
        "version": PARSER_VERSION,
        "parsed_at": datetime.now(timezone.utc).isoformat(),
        "total_experience_years": total_experience_years(ranges),
        "date_ranges": [{"start": s, "end": e} for s, e in ranges[:_MAX_JOBS]],
        "current_title": None,
        "employment_history": [],
        "education": [],
        "skills": [],
        "certifications": [],
        "languages": [],
        "fields_by": "deterministic",
    }

    if not use_llm:
        return parsed

    data = _llm_fields(body)
    if not data:
        return parsed

    parsed["current_title"] = str(data.get("current_title") or "").strip()[:120] or None
    parsed["employment_history"] = _jobs(data.get("employment_history"))
    parsed["education"] = _schools(data.get("education"))
    parsed["skills"] = _str_list(data.get("skills"), _MAX_SKILLS)
    parsed["certifications"] = _str_list(data.get("certifications"), _MAX_CERTS)
    parsed["languages"] = _str_list(data.get("languages"), _MAX_LANGUAGES)
    parsed["fields_by"] = "llm"
    return parsed
