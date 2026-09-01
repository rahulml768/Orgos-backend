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
     ("company_profile", "brand_profile")),
    ("learned", "What the team has learned",
     ("agent_learning", "workflow_learning")),
    ("findings", "Findings and research",
     ("insight", "research_finding", "research")),
    ("observations", "Noticed along the way",
     ("observation", "conversation_summary")),
]

_FIELDS = ("id, title, content, memory_type, source, source_url, created_at, "
           "confidence_score, verified, times_referenced")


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
    out = [{"key": "decisions", "label": "Decisions on the record",
            "entries": _decisions(company_id, limit_per_section)}]
    for key, label, kinds in SECTIONS:
        try:
            rows = (supabase.table("memories").select(_FIELDS)
                    .eq("company_id", company_id)
                    .in_("memory_type", list(kinds))
                    .order("created_at", desc=True)
                    .limit(limit_per_section).execute().data) or []
        except Exception as e:
            # One section failing is not a reason to show the founder an error page for
            # the whole of what the product knows.
            log.warning(f"knowledge section {key} unavailable: {e}")
            rows = []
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
