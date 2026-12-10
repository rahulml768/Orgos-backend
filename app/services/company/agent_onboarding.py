"""An agent's onboarding: what it was given, what it understood, and the founder's word on it.

Every agent already had the pieces a new hire is given - a brief that says what they do, the
company they work for, the tools they hold, and (for departments that plan their week) the
work that is theirs this week. None of it was in front of the founder, and nothing ever asked
the agent to say back what it had made of it. A wrong reading - who the buyer is, what it may
send unasked - surfaced only as wrong work, one draft at a time.

So the card shows the pieces as they stand, the agent says in its own words what it
understood and what it would need to ask, and the founder confirms it or corrects it in a
sentence. A correction is not a note on the card: it is saved as a standing direction for that
agent and read into every run of it, above anything else in its memory (see
EmployeeAgent._memory_context). A confirmation is dated, and stops counting once a newer
direction changes what was confirmed.
"""

from __future__ import annotations

import json
import time

from app.core.logger import get_logger

log = get_logger(__name__)

#: A standing direction from the founder to one agent - read into every run of it.
FOUNDER_DIRECTION = "founder_direction"
#: The founder read the agent's understanding and said it is right.
CONFIRMED = "onboarding_confirmed"
#: Kinds that are not "past work" and are read through their own path.
NOT_PAST_WORK = (FOUNDER_DIRECTION, CONFIRMED)

#: The read-back is a model call; the pieces it reads change at most weekly.
_CACHE_SECONDS = 6 * 3600
_cache: dict[str, tuple[float, dict]] = {}

_READBACK = """You are {name}, the {role} at {company}, starting in this job. Below is everything
you were given: what the company does, your brief, your tools, this week's work that is yours,
and anything the founder has told you directly.

Say back, in your own words and in the first person, what you understood - the way a new hire
tells their manager at the end of day one, so a wrong reading is caught before it becomes wrong
work. Cover: what your job is here, who the work is for, what you will do this week, and what
you will never do without the founder's approval. Use only what is below; where something you
would need is missing, do not fill it in - ask it.

Then the questions you would ask before starting: only things that only the founder can answer
and that change how you would do the job. None if nothing is missing.

Return JSON only: {{"understood": ["3 to 5 short first-person sentences"],
 "questions": ["0 to 3 short questions"]}}"""


def _db():
    from app.db.client import supabase
    return supabase


def _rows_of(company_id: str, agent_id: str, kind: str, limit: int = 20) -> list[dict]:
    try:
        return (_db().table("memories").select("id,content,created_at")
                .eq("company_id", company_id).eq("agent_id", agent_id)
                .eq("memory_type", kind).order("created_at", desc=True)
                .limit(limit).execute().data or [])
    except Exception as e:
        log.warning(f"onboarding: could not read {kind} for {agent_id}: {e}")
        return []


def directions(company_id: str, agent_id: str) -> list[dict]:
    """What the founder has told this agent about its job, oldest first."""
    return [{"id": r.get("id"), "text": str(r.get("content") or ""), "at": r.get("created_at")}
            for r in reversed(_rows_of(company_id, agent_id, FOUNDER_DIRECTION))]


def directions_block(company_id: str, agent_id: str) -> str:
    """The founder's standing directions, as a block for the agent's own context."""
    said = [d["text"] for d in directions(company_id, agent_id) if d["text"].strip()]
    if not said:
        return ""
    return ("WHAT THE FOUNDER TOLD YOU ABOUT YOUR JOB - it always applies, and where anything "
            "else in your memory or brief says otherwise, this wins:\n"
            + "\n".join(f"- {s}" for s in said))


def _week(company_id: str, department: str, role: str) -> dict:
    """This week's mission of the department, and the pieces of it that are this role's."""
    try:
        rows = (_db().table("department_signals").select("payload,created_at")
                .eq("company_id", company_id).eq("department", department)
                .like("kind", "%_WEEKLY_REVIEW").order("created_at", desc=True)
                .limit(1).execute().data or [])
    except Exception as e:
        log.debug(f"onboarding: no week for {department}: {e}")
        rows = []
    payload = (rows[0].get("payload") or {}) if rows else {}
    items = [{"day": w.get("day"), "what": w.get("what"), "done_when": w.get("done_when")}
             for w in (payload.get("work") or [])
             if isinstance(w, dict) and w.get("role") == role and w.get("what")]
    return {"mission": str(payload.get("mission") or ""), "items": items}


def _tools(company_id: str, providers: list) -> list[dict]:
    from app.repositories.integration_repository import IntegrationRepository
    from app.utils.provider_utils import is_provider_connected
    repo = IntegrationRepository()
    out = []
    for p in providers or []:
        try:
            connected = is_provider_connected(repo, company_id, str(p))
        except Exception:
            connected = False
        out.append({"provider": str(p), "connected": bool(connected)})
    return out


def _pieces(company_id: str, agent_id: str) -> dict | None:
    from app.repositories.agent_repository import AgentRepository
    from app.services.departments.mission import _remit
    agents = AgentRepository()
    node = agents.get_node(agent_id)
    if not node:
        return None
    # An agent row carries no company of its own - its department does. Checked here, not
    # only at the route, because this reads another company's brief if it is wrong.
    dept = agents.get_department(node.get("department_id")) or {}
    if str(dept.get("company_id") or "") != str(company_id):
        return None
    company = agents.get_company(company_id) or {}
    director = agents.get_node(node.get("parent_id")) if node.get("parent_id") else None
    role = str(node.get("role") or "")
    return {
        "agent": {"id": str(node.get("id")), "name": node.get("name"), "role": role,
                  "field": node.get("field") or ""},
        # The founder's own description first; most companies never wrote one, and what we
        # read off their site is what every other agent works from.
        "company": {"name": company.get("name") or "",
                    "what": str(company.get("description") or company.get("knowledge") or "")[:1200]},
        "department": dept.get("name") or "",
        "director": (director or {}).get("name") or "",
        "job": _remit(node.get("system_prompt") or "", role),
        "tools": _tools(company_id, node.get("tools") or []),
        "week": _week(company_id, dept.get("name") or "", role),
        "directions": directions(company_id, agent_id),
    }


def _readback(company_id: str, pieces: dict, *, refresh: bool = False) -> dict:
    key = json.dumps([company_id, pieces["agent"]["id"], pieces["job"], pieces["week"],
                      [d["text"] for d in pieces["directions"]],
                      [t for t in pieces["tools"] if t["connected"]]], sort_keys=True, default=str)
    hit = _cache.get(key)
    if hit and not refresh and time.time() - hit[0] < _CACHE_SECONDS:
        return hit[1]
    from app.agents.base import GROQ_TEMPERATURE_CHAT, llm
    agent = pieces["agent"]
    given = {k: pieces[k] for k in ("company", "department", "director", "job", "tools", "week")}
    given["founder_told_you"] = [d["text"] for d in pieces["directions"]]
    prompt = _READBACK.format(name=agent["name"] or "the new hire",
                              role=(agent["role"] or "specialist").replace("_", " "),
                              company=pieces["company"]["name"] or "the company")
    out: dict = {}
    try:
        resp = llm([{"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(given, ensure_ascii=False, default=str)}],
                   None, GROQ_TEMPERATURE_CHAT, max_tokens=900)
        raw = (resp.choices[0].message.content or "").strip()
        s, e = raw.find("{"), raw.rfind("}")
        out = json.loads(raw[s:e + 1]) if s != -1 and e > s else {}
    except Exception as e:
        log.warning(f"onboarding read-back failed for {agent['id']}: {e}")
    readback = {"understood": [str(x) for x in (out.get("understood") or []) if str(x).strip()][:5],
                "questions": [str(x) for x in (out.get("questions") or []) if str(x).strip()][:3]}
    if readback["understood"]:
        _cache[key] = (time.time(), readback)
    return readback


def card(company_id: str, agent_id: str, *, refresh: bool = False) -> dict | None:
    """Everything the founder needs to see and say about one agent's onboarding."""
    pieces = _pieces(company_id, agent_id)
    if pieces is None:
        return None
    confirmed = _rows_of(company_id, agent_id, CONFIRMED, limit=1)
    confirmed_at = confirmed[0].get("created_at") if confirmed else None
    latest_direction = max((d["at"] or "" for d in pieces["directions"]), default="")
    # A confirmation covers what was confirmed: a newer direction changes that.
    still_confirmed = bool(confirmed_at) and str(confirmed_at) > str(latest_direction)
    return {**pieces, "readback": _readback(company_id, pieces, refresh=refresh),
            "confirmed_at": confirmed_at if still_confirmed else None}


def _save(company_id: str, agent_id: str, kind: str, text: str) -> dict | None:
    from app.repositories.memory_repository import MemoryRepository
    return MemoryRepository().save(company_id, kind, content=text, source="founder",
                                   agent_id=agent_id, permanent=True)


def confirm(company_id: str, agent_id: str) -> dict | None:
    pieces = _pieces(company_id, agent_id)
    if pieces is None:
        return None
    _save(company_id, agent_id, CONFIRMED,
          f"The founder confirmed {pieces['agent']['name']}'s understanding of the job.")
    return card(company_id, agent_id)


def correct(company_id: str, agent_id: str, note: str) -> dict | None:
    """Save the founder's correction as a standing direction, then read back again."""
    note = " ".join(str(note or "").split())[:1000]
    if not note or _pieces(company_id, agent_id) is None:
        return None
    _save(company_id, agent_id, FOUNDER_DIRECTION, note)
    return card(company_id, agent_id, refresh=True)
