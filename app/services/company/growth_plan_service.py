"""The founder's first growth plan - written by Alex before they have asked for anything.

A new founder lands in an empty chat box and does not know what to ask. Most people who
sign up are not marketers or salespeople; that is why they signed up. So the first thing
they see is not a blank prompt but a plan for THEIR company: where it stands, what the
next four weeks look like, who on their team does each part, which tools to connect, and
the few decisions only they can make.

Everything in it comes from what onboarding actually gathered - their stated goals, the
crawl of their site, the competitor research, the brand strategy, the team that was
installed, the tools already connected. The model is told to plan from that evidence and
to say what it had to assume; it is never handed a template or an example plan, because a
plan built from an example is the example with the name changed.

Delivered as a chat thread, so "start week one" lands in a conversation Alex can act on.
Opened the moment onboarding completes with a line saying the plan is being written; the
plan itself replaces nothing and follows as the next message once research is in.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.core.logger import get_logger

log = get_logger(__name__)

#: One plan per company, ever, keyed on the chat thread's external_ref.
_REF = "growth_plan:first"
_TITLE = "Your first growth plan"

#: Providers Alex can offer as one-click connect cards (must match integration slugs).
_CONNECTABLE = {
    "gmail": "Gmail", "linkedin": "LinkedIn", "google_analytics": "Google Analytics",
    "google_search_console": "Search Console", "google_ads": "Google Ads",
    "meta_ads": "Meta Ads", "hubspot": "HubSpot", "salesforce": "Salesforce",
    "slack": "Slack", "mailchimp": "Mailchimp", "wordpress": "WordPress",
    "instagram": "Instagram", "google_calendar": "Google Calendar",
}

#: How long to wait for onboarding research (site crawl, competitors, strategy) to land
#: before planning from whatever is there. A plan without research is thinner; a plan that
#: never arrives is worse.
_RESEARCH_WAIT_S = 360
_RESEARCH_POLL_S = 20
_writer_lock_guard = threading.Lock()
_writer_locks: dict[str, threading.Lock] = {}
_thread_locks: dict[str, threading.Lock] = {}

# One writer within a process, plus a persisted claim on the pending note for other
# API processes. A dead process can be recovered by reading this owned thread; normal
# chat polling cannot create an unbounded stream of expensive retries.
_WRITER_LEASE_S = 900
_MAX_ATTEMPTS = 2
_OPEN_WAIT_S = 10
_WRITER_LOCK = threading.Lock()


@dataclass
class _Writer:
    session_id: str | None = None
    ready: threading.Event = field(default_factory=threading.Event)
    pending_id: str | None = None
    token: str = field(default_factory=lambda: str(uuid4()))


_WRITERS: dict[str, _Writer] = {}

_FAILED_TEXT = (
    "I couldn't finish your plan just now. Your onboarding is saved. "
    "Say **“make my growth plan”** and I'll help you finish it here."
)

_PENDING_TEXT = (
    "Welcome in. I'm reading your company now - your site and what is public about your "
    "market - and writing your first growth plan: where you stand, the next four "
    "weeks, and who on your team does each part.\n\n"
    "It'll appear right here in a couple of minutes. You don't need to do anything."
)


def _sessions():
    from app.repositories.chat_repository import ChatSessionRepository
    return ChatSessionRepository()


def _messages():
    from app.repositories.chat_repository import ChatMessageRepository
    return ChatMessageRepository()


def open_plan_thread(company_id: str) -> str | None:
    # Installation API and background setup may open this thread simultaneously.
    with _writer_lock_guard:
        lock = _thread_locks.setdefault(company_id, threading.Lock())
    with lock:
        return _open_plan_thread_once(company_id)


def _open_plan_thread_once(company_id: str) -> str | None:
    """Create (or find) the plan thread and put the 'writing it now' note in it.

    Returns the session id so onboarding can send the founder straight to it. Never raises:
    a thread that could not be opened must not fail onboarding.
    """
    try:
        sessions = _sessions()
        existing = sessions.find_by_external_ref(company_id, _REF)
        if existing:
            return existing.get("id")
        session = sessions.create_session(company_id, title=_TITLE, external_ref=_REF, pinned=True)
        _messages().add(session["id"], "assistant", _PENDING_TEXT,
                        metadata={"proactive": True, "growth_plan_pending": True})
        return session.get("id")
    except Exception as e:
        # The unique (company_id, external_ref) key may have been won by another
        # process between our read and insert. Return its thread rather than failing
        # onboarding or opening a different conversation.
        try:
            existing = _sessions().find_by_external_ref(company_id, _REF)
            if existing:
                return existing.get("id")
        except Exception:
            pass
        log.warning(f"growth plan thread not opened for {company_id}: {e}")
        return None


def start(company_id: str) -> str | None:
    """Open the thread now and reserve one background writer for this company."""
    return _start(company_id)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _lease_live(metadata: dict) -> bool:
    try:
        expiry = datetime.fromisoformat(str(metadata.get("growth_plan_writer_expires_at")
                                           or "").replace("Z", "+00:00"))
        return expiry > _now()
    except (ValueError, TypeError):
        return False


def _finished(rows: list[dict]) -> bool:
    return any((m.get("metadata") or {}).get("growth_plan") for m in rows)


def _pending(rows: list[dict]) -> dict | None:
    return next((m for m in rows if (m.get("metadata") or {}).get("growth_plan_pending")), None)


def _claim_pending(writer: _Writer, pending: dict) -> bool:
    meta = pending.get("metadata") or {}
    if _lease_live(meta):
        return False
    try:
        attempts = int(meta.get("growth_plan_attempts") or 0)
    except (ValueError, TypeError):
        attempts = _MAX_ATTEMPTS
    repo = _messages()
    if attempts >= _MAX_ATTEMPTS:
        # A second process dying mid-write must not leave an eternal "writing" note.
        # The CAS also ensures repeated polling writes this notice only once.
        if not meta.get("growth_plan_recovery_exhausted"):
            changed = repo.compare_and_set_metadata(pending["id"], writer.session_id,
                meta, {"growth_plan_status": "failed", "growth_plan_recovery_exhausted": True})
            if changed and not any((m.get("metadata") or {}).get("growth_plan_failed")
                                   for m in repo.get_by_session(writer.session_id)):
                repo.add(writer.session_id, "assistant", _FAILED_TEXT,
                         metadata={"proactive": True, "growth_plan_failed": True})
        return False
    claimed = repo.compare_and_set_metadata(pending["id"], writer.session_id, meta, {
        "growth_plan_attempts": attempts + 1,
        "growth_plan_status": "writing",
        "growth_plan_writer_id": writer.token,
        "growth_plan_writer_expires_at": (_now() + timedelta(seconds=_WRITER_LEASE_S)).isoformat(),
    })
    if claimed:
        writer.pending_id = pending["id"]
    return bool(claimed)


def _update_claim(writer: _Writer, patch: dict) -> bool:
    """Only the writer still holding this pending note may finish or renew it."""
    rows = _messages().get_by_session(writer.session_id)
    pending = next((m for m in rows if m.get("id") == writer.pending_id), None)
    meta = (pending or {}).get("metadata") or {}
    if not pending or meta.get("growth_plan_writer_id") != writer.token:
        return False
    return bool(_messages().compare_and_set_metadata(writer.pending_id, writer.session_id,
                                                     meta, patch))


def _release_local(company_id: str, writer: _Writer) -> None:
    with _WRITER_LOCK:
        if _WRITERS.get(company_id) is writer:
            _WRITERS.pop(company_id, None)
    writer.ready.set()


def _start(company_id: str, existing_session_id: str | None = None) -> str | None:
    if not company_id:
        return None
    # Reserve before any session creation. Repeated completion can race even before
    # the first caller has inserted its thread, not only while the LLM is running.
    with _WRITER_LOCK:
        writer = _WRITERS.get(company_id)
        owned = writer is None
        if owned:
            writer = _Writer()
            _WRITERS[company_id] = writer
    if not owned:
        writer.ready.wait(_OPEN_WAIT_S)
        return writer.session_id
    launched = False
    try:
        writer.session_id = existing_session_id or open_plan_thread(company_id)
        writer.ready.set()
        if not writer.session_id:
            return None
        rows = _messages().get_by_session(writer.session_id)
        if _finished(rows):
            return writer.session_id
        pending = _pending(rows)
        if not pending:
            pending = _messages().add(writer.session_id, "assistant", _PENDING_TEXT,
                metadata={"proactive": True, "growth_plan_pending": True})
        if not _claim_pending(writer, pending):
            return writer.session_id
        threading.Thread(target=_run_writer, args=(company_id, writer), daemon=True).start()
        launched = True
        return writer.session_id
    except Exception as e:
        log.warning(f"growth plan writer not started for {company_id}: {e}")
        if writer.pending_id:
            try:
                _update_claim(writer, {"growth_plan_writer_id": None,
                    "growth_plan_writer_expires_at": None, "growth_plan_status": "failed"})
                _messages().add(writer.session_id, "assistant", _FAILED_TEXT,
                    metadata={"proactive": True, "growth_plan_failed": True})
            except Exception:
                pass
        return writer.session_id
    finally:
        if not launched:
            _release_local(company_id, writer)


def recover_pending(company_id: str, session_id: str, rows: list[dict]) -> None:
    """Resume only this company's existing pending welcome plan on an authorized read.

    It never creates a session and only schedules a writer; research and LLM work stay
    off the request. The caller must already have passed the Alex chat permission guard.
    """
    if not _pending(rows) or _finished(rows):
        return
    try:
        session = _sessions().get_session(session_id, company_id)
        if (not session or session.get("id") != session_id
                or session.get("company_id") != company_id
                or session.get("external_ref") != _REF):
            return
        _start(company_id, existing_session_id=session_id)
    except Exception as e:
        log.warning(f"growth plan recovery not started for {company_id}: {e}")


def _run_writer(company_id: str, writer: _Writer) -> None:
    try:
        _write_when_ready(company_id, writer.session_id, writer)
    finally:
        _release_local(company_id, writer)


# ── evidence ────────────────────────────────────────────────────────────────

_ACRONYMS = {"seo", "sdr", "icp", "hr", "ai", "crm", "cmo", "ceo", "pr", "ux", "ui"}


def _role_title(t: dict) -> str:
    """A readable job title from the role slug ('sales_development_rep' -> 'Sales
    Development Rep'). `field` is a description of the specialism, often a sentence long,
    which reads badly next to a name - it is kept separately as `focus` for the planner."""
    field = str(t.get("field") or "").strip()
    if field and len(field) <= 28:
        return field  # already a readable title, casing and all ('SEO & organic search')
    slug = str(t.get("role") or "").replace("_", " ").strip()
    words = [w.upper() if w.lower() in _ACRONYMS else w.capitalize() for w in slug.split()]
    return " ".join(words) or field

def _research_ready(company_id: str) -> bool:
    """True once the crawl and strategy onboarding kicked off have landed."""
    try:
        from app.repositories.memory_repository import MemoryRepository
        from app.repositories.company_repository import CompanyRepository
        company = CompanyRepository().find_one(id=company_id) or {}
        if company.get("website") and not (company.get("knowledge") or "").strip():
            return False
        return bool(MemoryRepository().get_by_type(company_id, "brand_profile", limit=1))
    except Exception:
        return True


def _json_after_brace(raw: str) -> dict:
    i = (raw or "").find("{")
    if i < 0:
        return {}
    try:
        d = json.loads(raw[i:])
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def gather(company_id: str) -> dict:
    """Everything onboarding learned, in one place. Each part is best-effort."""
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.search_config_repository import SearchConfigRepository
    from app.repositories.memory_repository import MemoryRepository
    from app.repositories.department_repository import DepartmentEmployeeRepository
    from app.repositories.integration_repository import IntegrationRepository

    out: dict = {}
    try:
        c = CompanyRepository().find_one(id=company_id) or {}
        out["company"] = {k: c.get(k) for k in
                          ("name", "website", "industry", "description", "company_size")}
        out["site_facts"] = (c.get("knowledge") or "")[:4000]
    except Exception as e:
        log.debug(f"growth plan: company read failed: {e}")
    try:
        cfg = SearchConfigRepository().get(company_id) or {}
        out["stated"] = {k: cfg.get(k) for k in
                         ("goals", "target_audience", "target_markets", "competitors")}
    except Exception:
        out["stated"] = {}
    mem = MemoryRepository()
    try:
        rows = mem.get_by_type(company_id, "brand_profile", limit=1)
        out["strategy"] = _json_after_brace(rows[0].get("content") or "") if rows else {}
    except Exception:
        out["strategy"] = {}
    try:
        out["competitor_research"] = [
            (r.get("content") or "")[:900]
            for r in mem.get_by_type(company_id, "competitor_intel", limit=4)]
    except Exception:
        out["competitor_research"] = []
    try:
        discovered = mem.get_by_type(company_id, 'competitor_discovery', limit=1)
        raw = (discovered[0].get('content') or '') if discovered else ''
        start_at = raw.find('[')
        out['discovered_competitors'] = json.loads(raw[start_at:]) if start_at >= 0 else []
    except Exception:
        out['discovered_competitors'] = []
    try:
        team = DepartmentEmployeeRepository().get_all_active_by_company(company_id)
        out["team"] = [
            {"name": t.get("name"), "role": _role_title(t),
             "focus": str(t.get("field") or "").strip()[:120],
             "department": (t.get("departments") or {}).get("name")}
            for t in team if t.get("name")]
    except Exception:
        out["team"] = []
    try:
        rows = IntegrationRepository().get_by_company(company_id)
        out["connected"] = sorted({r.get("provider") for r in rows
                                   if r.get("status") == "connected" and r.get("provider")})
    except Exception:
        out["connected"] = []
    return out


# ── the plan ────────────────────────────────────────────────────────────────

_PLANNER = """You are Alex, chief of staff of an AI organization, writing the first growth plan
for a founder who has just joined. They are probably not a marketer or a salesperson - that is
why they are here. They should finish reading it thinking "this understands my business, and
I know exactly what happens next".

Plan ONLY from the evidence below. It is everything onboarding learned about this company.

How to plan well:
- Start from their stated goals. If they gave none, infer the most sensible first goal from what
  the business is, and say in "assumptions" that you inferred it.
- "where_you_stand" is an honest read of today, drawn from the evidence - their positioning, the
  audience they described, what their site shows, how they compare with the competitors that
  were researched, what is not set up yet (no tools connected, no content yet). Each point names
  where it came from. Never state a metric (traffic, rank, conversion, revenue) the evidence does
  not contain.
- Four weeks, each with one clear theme. Early weeks build foundations that later weeks depend on;
  a week never asks for something an earlier week has not made possible.
- Every task is concrete work a team member will actually do, owned by ONE person from the team
  list whose ROLE fits the task - give their exact name AND their exact role, because several
  people share a first name. If no one's role fits something the plan needs, do not stretch
  someone else to cover it - put it in "gaps".
- The team is AI. It researches, writes, designs, analyses, drafts and works inside connected tools.
  It cannot take a call, attend a meeting, talk to a customer live or sign anything - that work is
  the founder's, and belongs in "your_part".
- Connecting an account is the founder's own act too - it is their login - so it is never a
  team member's task. A tool that is not connected yet goes in "connect", with what it unlocks;
  the week's tasks are what the team can make without it, and a task that only works once a tool
  is connected belongs in a later week and says so. Never ask the founder to share a password,
  login or credentials - a tool is connected on the Integrations page and nowhere else.
- Name a tool the company uses (a CMS, a form builder, a CRM) only when the evidence shows they use
  it; otherwise say what the work makes ("a demo-request form on the site"), not where it lives.
- Mark needs_approval true for anything a customer, prospect or the public would see, and for any
  spend. Those wait for the founder.
- Numbers - targets, budgets, prices, spend limits, counts of results - come only from the
  evidence. If a task needs a budget or a target the founder has not given, ask for it in
  "your_part" instead of choosing one. Quantities of work you plan to produce (three posts, one
  audit) are fine; amounts of money and outcomes you would be promising are not.
- "connect": the tools that would make this plan work better and are not connected yet, most
  useful first, each with the specific reason for THIS plan. Only from this list of providers:
  {providers}
- "your_part": the few decisions or inputs only the founder can give (budget, an offer, a
  customer to talk to), phrased as short asks.
- Write plainly, warmly and specifically. No hype, no filler, no generic growth advice that would
  fit any company.

EVIDENCE:
{evidence}

Return JSON only:
{{"headline": "one sentence on what the next month will achieve for this company",
 "where_you_stand": [{{"point": "...", "from": "your site | your onboarding answers | competitor research | company strategy | your setup"}}],
 "focus": {{"goal": "...", "measure": "...", "target": "number from the founder or null"}},
 "weeks": [{{"week": 1, "theme": "...", "tasks": [{{"task": "...", "owner": "exact person name from the team", "owner_role": "their exact role", "why": "...", "needs_approval": false}}]}}],
 "connect": [{{"provider": "slug from the list", "why": "..."}}],
 "your_part": ["..."],
 "gaps": ["..."],
 "assumptions": ["..."]}}"""


#: What a plan decides rather than reports, for the claim check.
_PLAN_CHOICES = ("This is a four-week plan: its themes, tasks, owners, reasons, topics and asks are "
                 "choices - keep them, unless one states something about this company or a rival as "
                 "fact (a guarantee, a rank, what it offers or to whom, a number) that the evidence does "
                 "not say; a task built on such a claim (a \"delivery guarantee\" email for a company "
                 "that guarantees nothing) is rewritten to what the evidence does say.")


#: The plan is written before the playbook's documents, which are its next step. Unaware of
#: that, it opened week one with "Finalize the five core documents" and "Develop the brand voice
#: guide": the strategy copied both, the team wrote a second brand voice file beside the
#: playbook's own, and both steps blocked waiting on documents already on their way.
_FOUNDATION_IS_WRITTEN = (
    "The five foundation documents - product information, marketing strategy, competitor analysis, "
    "brand voice and content strategy - are written for this company automatically, straight after "
    "this plan. No week item writes, drafts, finalises or reworks any of them, or makes a separate "
    "guide covering the same ground; plan the work that uses them instead.")


def _plan(evidence: dict) -> dict:
    from app.agents.ceo.agent import _llm_call_resilient, GROQ_MODEL
    from app.services.departments.marketing_setup import source_rules, split_sources
    primary, drafts = split_sources(evidence)
    prompt = _PLANNER.format(
        providers=", ".join(f"{k} ({v})" for k, v in _CONNECTABLE.items()),
        evidence=json.dumps({"sources": primary, "our_earlier_drafts": drafts},
                            default=str, ensure_ascii=False)[:14000])
    prompt = prompt.replace("\nReturn JSON only:", "\n" + source_rules() + "\n" + _FOUNDATION_IS_WRITTEN
                            + "\n\nReturn JSON only:", 1)
    resp = _llm_call_resilient(
        model=GROQ_MODEL, temperature=0.3, max_tokens=6000,
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": prompt}])
    return _json_after_brace((resp.choices[0].message.content or "").strip())


def _clean(plan: dict, evidence: dict) -> dict:
    """Hold the plan to the facts it cannot be trusted to keep by itself."""
    by_name: dict[str, list[dict]] = {}
    for m in evidence.get("team") or []:
        by_name.setdefault(str(m.get("name")).strip().lower(), []).append(m)

    def _who(owner: str, role: str) -> dict | None:
        options = by_name.get(owner.lower()) or []
        if len(options) == 1:
            return options[0]
        role = role.lower()
        for m in options:
            mr = str(m.get("role")).lower()
            if role and (role in mr or mr in role):
                return m
        return None  # ambiguous or unknown - never guess which of two people it meant
    connected = set(evidence.get("connected") or [])
    gaps = [g for g in (plan.get("gaps") or []) if isinstance(g, str) and g.strip()]
    weeks = []
    for w in (plan.get("weeks") or [])[:4]:
        tasks = []
        for t in (w.get("tasks") or [])[:5]:
            owner = str(t.get("owner") or "").strip()
            hit = _who(owner, str(t.get("owner_role") or "").strip())
            if not hit:
                # An owner who is not on the team is a promise the team cannot keep.
                if t.get("task"):
                    gaps.append(str(t["task"]))
                continue
            tasks.append({**t, "owner": hit["name"], "role": hit.get("role"),
                          "department": hit.get("department")})
        if tasks:
            weeks.append({**w, "tasks": tasks})
    connect = []
    seen = set()
    for c in plan.get("connect") or []:
        p = str(c.get("provider") or "").strip().lower()
        if p in _CONNECTABLE and p not in connected and p not in seen:
            seen.add(p)
            connect.append({"provider": p, "why": str(c.get("why") or "").strip()})
    return {**plan, "weeks": weeks, "connect": connect[:5], "gaps": gaps[:4]}


#: Where a "where you stand" point came from, in the founder's words. The planner is
#: given friendly labels but sometimes echoes the evidence key instead.
_SOURCE_LABEL = {
    "site_facts": "your site", "site": "your site", "website": "your site",
    "stated": "your onboarding answers", "company": "your onboarding answers",
    "company description": "your onboarding answers", "strategy": "company strategy", "company_strategy": "company strategy",
    "company strategy": "company strategy", "brand_profile": "company strategy",
    "competitor_research": "competitor research", "connected": "your setup",
    "team": "your setup",
}


def _one_line(v) -> str:
    return " ".join(str(v or "").split())


def render(plan: dict, company_name: str) -> str:
    """The plan as the founder reads it - scannable, specific, one clear next step."""
    L: list[str] = []
    head = (plan.get("headline") or "").strip()
    L.append(f"## Your growth plan for {company_name}" if company_name else "## Your growth plan")
    if head:
        L.append(f"**{head}**")
    focus = plan.get("focus") or {}
    if focus.get("goal"):
        target = focus.get("target")
        line = f"🎯 **Focus:** {focus['goal']}"
        if focus.get("measure"):
            m = _one_line(focus["measure"])
            line += f" · measured by {m[:1].lower() + m[1:]}"
        if target not in (None, "", "null"):
            line += f" · target {target}"
        L.append(line)

    stand = [s for s in plan.get("where_you_stand") or [] if s.get("point")]
    if stand:
        L.append("### Where you stand today")
        for st in stand[:5]:
            src = _one_line(st.get("from"))
            src = _SOURCE_LABEL.get(src.lower(), src)
            L.append(f"- {_one_line(st['point'])}" + (f" *({src})*" if src else ""))

    for w in plan.get("weeks") or []:
        L.append(f"### Week {w.get('week')} · {w.get('theme', '').strip()}")
        for t in w.get("tasks") or []:
            gate = " · ✋ **waits for your OK**" if t.get("needs_approval") else ""
            who = f"{t['owner']}" + (f", {t['role']}" if t.get("role") else "")
            L.append(f"- **{_one_line(t.get('task'))}** — {who}{gate}")
            if _one_line(t.get("why")):
                L.append(f"  *{_one_line(t['why'])}*")

    if plan.get("connect"):
        L.append("### Connect these to go further")
        L += [f"- **{_CONNECTABLE[c['provider']]}** — {c['why']}" for c in plan["connect"]]

    if plan.get("your_part"):
        L.append("### What I need from you")
        L += [f"- {p}" for p in plan["your_part"][:4]]

    notes = [*(f"Not covered yet: {g}" for g in plan.get("gaps") or []),
             *(f"Assumed: {a}" for a in plan.get("assumptions") or [])]
    if notes:
        L.append("### Worth knowing")
        L += [f"- {n}" for n in notes[:5]]

    # What happens next, said as it is: the teams that take the plan start week one on
    # their own (departments/founder_plan), so the founder is not told to ask for it.
    from app.services.departments.founder_plan import closing
    L.append(closing(plan))
    # Blocks are separated by a blank line; list items inside a block are not, so each
    # section reads as one list rather than a column of loose paragraphs.
    out: list[str] = []
    for line in L:
        is_item = line.startswith("- ") or line.startswith("  ")
        if out and is_item and (out[-1].startswith("- ") or out[-1].startswith("  ")
                                or "\n- " in out[-1]):
            out[-1] += "\n" + line
        else:
            out.append(line)
    return "\n\n".join(out)


def _write_when_ready(company_id: str, session_id: str, writer: _Writer | None = None) -> None:
    # Signup and Marketing installation can request the same first plan together. That is
    # settled by the durable writer claim (_Writer, above), which also holds across
    # processes; an in-process lock here would add nothing to it.
    try:
        waited = 0
        while waited < _RESEARCH_WAIT_S and not _research_ready(company_id):
            time.sleep(_RESEARCH_POLL_S)
            waited += _RESEARCH_POLL_S
        if _finished(_messages().get_by_session(session_id)):
            return
        if writer and not _update_claim(writer, {
                "growth_plan_writer_expires_at": (_now() + timedelta(seconds=_WRITER_LEASE_S)).isoformat()}):
            return
        evidence = gather(company_id)
        # Checked against what was read, not against the strategy draft it was planned from: that
        # draft's "guaranteed delivery" became a week-three "delivery guarantee" email.
        from app.services.departments.marketing_setup import check_fields, split_sources
        plan = _clean(check_fields(_plan(evidence), split_sources(evidence)[0], note=_PLAN_CHOICES), evidence)
        if not plan.get("weeks"):
            raise ValueError("plan came back with no usable weeks")
        name = ((evidence.get("company") or {}).get("name") or "").strip()
        body = render(plan, name)
        suggestions = [{"type": "connect_tool_suggestion", "provider": c["provider"],
                        "reason": c["why"]} for c in plan.get("connect") or []]
        # A slow former writer must not publish after its lease was reclaimed.
        if _finished(_messages().get_by_session(session_id)):
            return
        if writer and not _update_claim(writer, {
                "growth_plan_status": "committing",
                "growth_plan_writer_expires_at": (_now() + timedelta(seconds=_WRITER_LEASE_S)).isoformat()}):
            return
        _messages().add(session_id, "assistant", body, metadata={
            "proactive": True, "growth_plan": plan,
            "connect_suggestions": suggestions or None,
        })
        if writer:
            _update_claim(writer, {"growth_plan_status": "ready", "growth_plan_writer_id": None,
                                  "growth_plan_writer_expires_at": None})
        try:
            _sessions().touch(session_id)
        except Exception:
            pass
        log.info(f"growth plan written for {company_id}: "
                 f"{len(plan['weeks'])} weeks, {len(suggestions)} connect cards")
        # The plan says week one starts on its own, so start it: the teams that take the
        # plan hold their weekly review now, in a thread of their own. Guarded here because
        # by this line the founder already has the plan, and nothing after it may turn that
        # into "I couldn't finish your plan".
        try:
            from app.services.departments.founder_plan import kick
            kick(company_id)
        except Exception as e:
            log.warning(f"growth plan: week one not started for {company_id}: {e}")
    except Exception as e:
        log.warning(f"growth plan failed for {company_id}: {e}")
        try:
            if writer and not _update_claim(writer, {
                    "growth_plan_status": "failed", "growth_plan_writer_id": None,
                    "growth_plan_writer_expires_at": None}):
                return
            if not any((m.get("metadata") or {}).get("growth_plan_failed")
                       for m in _messages().get_by_session(session_id)):
                _messages().add(session_id, "assistant", _FAILED_TEXT,
                                metadata={"proactive": True, "growth_plan_failed": True})
        except Exception:
            pass
