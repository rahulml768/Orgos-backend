"""What only the founder knows, asked once: why they built it, what their field gets wrong, and what
happens on screen when someone uses it.

A company with no customers yet has no testimonial, no result and no usage figure, and posts written
from its site alone came out as the same sentence about saving time. These three answers are the
proof a new company does have. Posts take their angles from them, and the claim check counts them
as something the company has said, so a line resting on one is not flagged as invented.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

MEMORY_TYPE = "founder_voice"
#: Long enough for a real answer, short enough that one stays one point.
MAX_CHARS = 1200

#: (key, the question, what a good answer looks like). The order is the order they are shown in.
QUESTIONS = (
    ("story", "Why did you build this?",
     "The moment you decided - what happened that day, in two or three sentences, in your own words."),
    ("belief", "What does your field get wrong?",
     "One thing most people your buyers work with believe, that you think is wrong - and why."),
    ("moment", "What happens on screen?",
     "One real moment of using the product: what someone puts in, and what they get back."),
)
_KEYS = {key for key, _, _ in QUESTIONS}
#: How a post opens on each answer. Offered as one more angle, the belief was the sharpest first line
#: the company had and no post took it.
_AS_ANGLE = {"story": "the founder's own reason for building it - open on what happened",
             "belief": "the founder's view of what the field gets wrong - open on it as the line the reader "
                       "does not expect",
             "moment": "one real moment of the product at work - open on what goes in and what comes back"}


def _repo():
    from app.repositories.memory_repository import MemoryRepository
    return MemoryRepository()


def _rows(company_id: str) -> list[dict]:
    return _repo().get_by_type(company_id, MEMORY_TYPE, limit=50) or []


def _split(row: dict) -> tuple[str, str]:
    key, _, text = str(row.get("content") or "").partition(": ")
    return (key, text.strip()) if key in _KEYS else ("", "")


def answers(company_id: str) -> dict[str, dict]:
    """The latest answer to each question, with when it was given; a question not answered is absent."""
    out: dict[str, dict] = {}
    for row in _rows(company_id):                      # newest first
        key, text = _split(row)
        if key and key not in out and text:
            out[key] = {"answer": text, "updated_at": row.get("created_at")}
    return out


def questions(company_id: str) -> list[dict]:
    """Every question with its hint and the founder's answer, for the page that asks them."""
    given = answers(company_id)
    return [{"key": key, "question": q, "hint": hint, "answer": (given.get(key) or {}).get("answer", ""),
             "updated_at": (given.get(key) or {}).get("updated_at")} for key, q, hint in QUESTIONS]


def save(company_id: str, key: str, answer: str) -> dict:
    """Replace the answer to one question; an empty answer clears it."""
    if key not in _KEYS:
        raise KeyError(key)
    text = " ".join(str(answer or "").split())[:MAX_CHARS]
    repo = _repo()
    stale = [r.get("id") for r in _rows(company_id) if _split(r)[0] == key and r.get("id")]
    saved = None
    if text:
        # Kept for good: it is the founder's own word, not something to prune after ninety days.
        saved = repo.save(company_id, MEMORY_TYPE, title=key, content=text, source="founder", permanent=True)
        if not saved:
            raise RuntimeError("The answer could not be saved")
    if stale:
        repo.delete_ids(stale)
    return next(q for q in questions(company_id) if q["key"] == key) if saved or stale else \
        {"key": key, "answer": "", "updated_at": None}


def as_source(company_id: str) -> str:
    """The answers as the claim check reads them: what the founder has told us, in their words."""
    given = answers(company_id)
    lines = [f"- {q}: {given[key]['answer']}" for key, q, _ in QUESTIONS if key in given]
    return ("WHAT THE FOUNDER TOLD US IN THEIR OWN WORDS:\n" + "\n".join(lines)) if lines else ""


def as_angles(company_id: str) -> list[str]:
    """Each answer as a way into a post."""
    given = answers(company_id)
    return [f"{_AS_ANGLE[key]}: {given[key]['answer']}" for key, _, _ in QUESTIONS if key in given]
