"""What Alex knows about this company, as something the founder can actually read.

The understanding was already there - profile, decisions, what each specialist learned,
what research turned up - and none of it was visible anywhere. A founder could not tell
the difference between "it knows our pricing" and "it has been guessing all along", which
is the difference between trusting the product and checking every answer by hand.

Deliberately small. Not an inbox of everything the system ever wrote down: the internal
bookkeeping (a workflow ran, a page was checked) is noise to a founder and would bury the
handful of lines that are actually claims about their business. Only what Alex would say
out loud if asked "what do you know about us".

Every row carries where it came from and when, so a wrong line can be found and deleted
rather than argued with - which is the only way a memory that drifts ever gets fixed.
"""

import json
import re

from fastapi import APIRouter, Depends, HTTPException

from app.core.dependencies import get_current_user_with_session
from app.core.logger import get_logger
from app.core.response import success
from app.db.client import supabase

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
log = get_logger(__name__)

#: The memory kinds that are claims about the COMPANY, grouped the way a person would ask
#: about them. Everything not named here stays out - see the module docstring.
SECTIONS: list[tuple[str, str, tuple[str, ...]]] = [
    ("company", "The company itself",
     ("company_profile", "brand_profile", "company_document")),
    ("learned", "What the team has learned",
     ("agent_learning", "workflow_learning")),
    ("findings", "Findings and research",
     ("insight", "research_finding", "research")),
    ("observations", "Noticed along the way",
     ("observation", "conversation_summary")),
]

_FIELDS = ("id, title, content, memory_type, source, source_url, created_at, "
           "confidence_score, verified, times_referenced")


def _shorten(text: str, limit: int = 320) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


#: A line that only counts what a run produced. "Adapted social posts for 'X': 2
#: platforms" is a receipt, not something known about the company - and twelve of them
#: bury the two lines on the page that are.
_RECEIPT = re.compile(
    r":\s*\d+\s+(platform|post|variant|slide|asset|image|keyword|row|item)s?\b"
    r"|\b\d+\s+(posts?|variants?)\s+across\b",
    re.IGNORECASE)


#: The other shape a receipt takes: a run outcome with no number in it at all.
#: "Social post on twitter queued for approval" is what happened during a run, not
#: something learned about the company - and it slipped through a filter that was
#: looking for a count.
_RUN_OUTCOME = re.compile(
    r"\b(queued|scheduled|submitted|exported|drafted|generated|delivered|created)\b"
    r".{0,40}\b(for approval|for review|successfully|to the calendar|to drafts)\b"
    r"|\bqueued for approval\b",
    re.IGNORECASE)


def _is_receipt(row: dict) -> bool:
    text = str(row.get("content") or row.get("title") or "")
    return bool(_RECEIPT.search(text) or _RUN_OUTCOME.search(text))


def _readable_profile(row: dict) -> dict:
    """A brand profile as sentences, not as the JSON it is stored in.

    The profile is written by a model into one JSON column, which is the right way to
    store it and the wrong way to show it: the page printed the whole blob, unicode
    escapes included, and the three lines a founder actually wants were somewhere in the
    middle of it.
    """
    raw = str(row.get("content") or "")
    start = raw.find("{")
    if start < 0:
        return row
    try:
        data = json.loads(raw[start:])
    except Exception:
        return row
    if not isinstance(data, dict):
        return row
    bits: list[str] = []
    for label, value in (
        ("Category", data.get("company_category")),
        ("Positioning", data.get("company_positioning")),
        ("Mission", data.get("mission")),
        ("What we believe", data.get("core_worldview")),
        ("Primary message", (data.get("messaging_hierarchy") or {}).get("primary_message")),
        ("Audience", ", ".join(data.get("target_audience") or [])),
        ("Taglines", ", ".join(data.get("taglines") or [])),
        ("Competitors", ", ".join(data.get("competitors") or [])),
    ):
        text = " ".join(str(value or "").split())
        if text:
            bits.append(f"{label}: {text}")
    if not bits:
        return row
    out = dict(row)
    out["content"] = "\n".join(bits)
    return out


#: Words that say nothing about which entry this is. Without them, two unrelated lines
#: about a company can look alike simply because both are English.
_COMMON = frozenset("""
that this with from they them their there then than have will would could should about
your yours ours what when where which while because founder alex company team asked said
would need needs want wants make made create created using used also into over more most
""".split())


def _dedupe(rows: list[dict]) -> list[dict]:
    """One line per thing known, with a count when it was recorded more than once.

    The same decision was written four times and the same conversation summarised twelve,
    because the same work was repeated - which is true, and is not four things to know.
    Newest kept, because that is the wording that survived.
    """
    kept: list[dict] = []
    sigs: list[set] = []
    for r in rows:
        text = " ".join(str(r.get("content") or r.get("title") or "").split()).lower()
        if not text.strip():
            continue
        # WHAT THEY SHARE IS THEIR VOCABULARY, not their opening. Twelve summaries of the
        # same twelve-times-tested request began twelve different ways, so a prefix key
        # saw twelve different things and printed all of them.
        words = {w for w in re.findall(r"[a-z0-9']{4,}", text) if w not in _COMMON}
        if not words:
            words = {text[:60]}
        for i, prev in enumerate(sigs):
            shared = len(words & prev)
            # TWO RULERS, BECAUSE THE QUESTION CHANGES WITH LENGTH. For short lines,
            # near-identical wording is the only safe signal - Jaccard, which punishes
            # any difference. For long ones it is the wrong ruler: twelve summaries of
            # the same request scored 0.42 against each other and all twelve printed,
            # because each phrases the same events differently and every extra word
            # counts against the union. Containment asks the question actually being
            # asked - how much of the shorter entry appears in the longer one - and the
            # same pairs score 0.55-0.59 by it.
            same = (len(words) >= 30 and len(prev) >= 30
                    and shared / max(min(len(words), len(prev)), 1) >= 0.55) \
                or shared / max(len(words | prev), 1) >= 0.6
            if same:
                kept[i]["repeats"] = kept[i].get("repeats", 1) + 1
                break
        else:
            row = dict(r)
            row["repeats"] = 1
            kept.append(row)
            sigs.append(words)
    return kept


def _decisions(company_id: str, limit: int) -> list[dict]:
    """Decisions live in their own table - the same shape, read from where they are.

    Kept in this page because "what did we decide" is the question a founder actually has
    about what the product remembers; leaving it out because it is stored elsewhere would
    be organising the page around the schema instead of around them.
    """
    try:
        rows = (supabase.table("decisions")
                .select("id, summary, decision, rationale, decided_by, status, created_at")
                .eq("company_id", company_id)
                .order("created_at", desc=True)
                .limit(limit).execute().data) or []
    except Exception as e:
        log.warning(f"knowledge decisions unavailable: {e}")
        return []
    return [{
        "id": r.get("id"),
        "title": r.get("summary") or r.get("decision"),
        "content": r.get("decision"),
        "memory_type": "decision",
        "source": r.get("decided_by") or "",
        "created_at": r.get("created_at"),
        # Not deletable from here: a decision is a record of something that happened, and
        # the memories endpoint below would not find it in the table it deletes from.
        "readonly": True,
    } for r in rows if (r.get("summary") or r.get("decision"))]


@router.get("")
def company_knowledge(limit_per_section: int = 12,
                      auth: dict = Depends(get_current_user_with_session)):
    """Everything worth showing, grouped, newest first."""
    company_id = auth["session"]["active_company_id"]
    out: list[dict] = []
    decisions = _dedupe(_decisions(company_id, limit_per_section * 4))[:limit_per_section]
    if decisions:
        out.append({"key": "decisions", "label": "Decisions on the record",
                    "entries": decisions})
    for key, label, kinds in SECTIONS:
        try:
            rows = (supabase.table("memories").select(_FIELDS)
                    .eq("company_id", company_id)
                    .in_("memory_type", list(kinds))
                    .order("created_at", desc=True)
                    # Read wider than we show. Receipts and repeats are dropped below,
                    # and a section that fetched exactly its limit came back half empty.
                    .limit(limit_per_section * 4).execute().data) or []
        except Exception as e:
            # One section failing is not a reason to show the founder an error page for
            # the whole of what the product knows.
            log.warning(f"knowledge section {key} unavailable: {e}")
            rows = []
        if key == "learned":
            rows = [r for r in rows if not _is_receipt(r)]
        if key == "company":
            rows = [_readable_profile(r) for r in rows]
        rows = _dedupe(rows)[:limit_per_section]
        # An empty section reads as "the product knows nothing about you", when what
        # happened is that nothing worth showing was ever filed under that name.
        if rows:
            out.append({"key": key, "label": label, "entries": rows})
    return success(data={"sections": out})


@router.delete("/{memory_id}")
def forget(memory_id: str, auth: dict = Depends(get_current_user_with_session)):
    """Delete one line the founder says is wrong.

    Scoped to their own company on the way in, not trusted from the path: an id is a
    guessable handle and this endpoint removes something permanently.
    """
    company_id = auth["session"]["active_company_id"]
    try:
        owned = (supabase.table("memories").select("id")
                 .eq("id", memory_id).eq("company_id", company_id)
                 .limit(1).execute().data) or []
        if not owned:
            raise HTTPException(status_code=404, detail="No such entry")
        supabase.table("memories").delete().eq("id", memory_id).execute()
    except HTTPException:
        raise
    except Exception as e:
        log.warning(f"knowledge forget failed for {memory_id}: {e}")
        raise HTTPException(status_code=500, detail="Could not remove that entry")
    return success(data={"forgotten": memory_id})
