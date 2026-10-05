"""A meeting with a lead is work for the person on the team who takes it.

    booked -> the closer prepares the founder for the call, now: who they are (read, not
              recalled), what they have said to us, what to ask, what they are likely to
              push back on, and what we can truthfully answer.
    over   -> a proposal drafted from what is on file. Nobody on the team was in the room,
              so whatever depends on what was said there is listed to confirm - and the
              founder is asked for exactly that. It is a draft for them: no deal is opened
              and the lead does not move, because nothing has been sent to anyone.

A watcher finds both - a query over the department's own meetings, no model. What has been
prepared is remembered in department_signals, one row per meeting, so a booked call is
prepared once however many times the heartbeat passes it.

The order is set in code for the same reason the follow-up play's is: research is the tool
run on the company's own site, not something a model is asked whether it did; the call plan
and the proposal are the closer's own tools, called with what was found.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.departments.charters import Charter
from app.services.departments.watchers import lead_facts

log = get_logger(__name__)

MEETING_PREP = "SALES_MEETING_PREP"
PROPOSAL_DRAFT = "SALES_PROPOSAL_DRAFT"
#: How long a call is taken to last when the row says nothing: "over" is measured from here.
MEETING_MINUTES = 60
#: A call that ended longer ago than this while nothing ran stays missed - a proposal
#: arriving a week late is a question about something the founder has already dealt with.
PROPOSAL_WINDOW_DAYS = 3


def _when(value) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def due_meetings(meetings: list[dict], prepared: set[str], proposed: set[str],
                 now: datetime) -> tuple[list[dict], list[dict]]:
    """Which booked calls still need preparing, and which finished ones a proposal.

    Pure. A call with no time on it is prepared (it was booked) and never counted as over.
    """
    to_prepare, to_propose = [], []
    for m in meetings or []:
        mid, at = str(m.get("id")), _when(m.get("scheduled_for"))
        if m.get("status") == "booked" and mid not in prepared and (at is None or at > now):
            to_prepare.append(m)
        if m.get("status") in ("booked", "held") and mid not in proposed and at:
            ended = at + timedelta(minutes=MEETING_MINUTES)
            if ended <= now <= ended + timedelta(days=PROPOSAL_WINDOW_DAYS):
                to_propose.append(m)
    to_prepare.sort(key=lambda m: str(m.get("scheduled_for") or "9"))
    to_propose.sort(key=lambda m: str(m.get("scheduled_for")))
    return to_prepare, to_propose


def said_when(meeting: dict, zone: str | None) -> str:
    at = _when(meeting.get("scheduled_for"))
    if not at:
        return "no time recorded"
    try:
        from zoneinfo import ZoneInfo
        local, label = at.astimezone(ZoneInfo(zone)), zone
    except Exception:
        local, label = at, "UTC"
    return f"{local:%a %d %b, %H:%M} ({label})"


class MeetingWork:

    def __init__(self, loop):
        self.loop = loop

    def run(self, company: dict, dept: dict, charter: Charter, now: datetime) -> dict:
        from app.db.client import supabase
        from app.repositories.department_signal_repository import DepartmentSignalRepository

        company_id = company["id"]
        since = (now - timedelta(days=PROPOSAL_WINDOW_DAYS + 1)).isoformat()
        rows = (supabase.table("meetings").select("*").eq("company_id", company_id)
                .in_("status", ["booked", "held"])
                .or_(f"scheduled_for.is.null,scheduled_for.gte.{since}")
                .order("scheduled_for").limit(50).execute().data or [])
        if not rows:
            return {}
        store = DepartmentSignalRepository()
        to_prepare, to_propose = due_meetings(
            rows, store.subjects(company_id, dept["name"], MEETING_PREP, now=now),
            store.subjects(company_id, dept["name"], PROPOSAL_DRAFT, now=now), now)
        out: dict[str, int] = {}
        # One of each per tick: each is research plus a document, and a founder with five
        # calls booked must not turn the heartbeat into one long job.
        for meeting, kind, work in ((to_prepare[:1], MEETING_PREP, self._prepare),
                                    (to_propose[:1], PROPOSAL_DRAFT, self._propose)):
            for m in meeting:
                lead = self._lead(company_id, m.get("lead_id"))
                if not lead:
                    continue
                # Recorded first, so a run cut short is not a call prepared twice.
                row = store.record({
                    "company_id": company_id, "department": dept["name"], "kind": kind,
                    "subject_ids": [str(m["id"])], "acted_on": [str(lead["id"])],
                    "payload": {"meeting": {k: m.get(k) for k in (
                        "id", "scheduled_for", "notes", "provider")}},
                    "decision": "existing",
                    "reason": ("Call prep" if kind == MEETING_PREP else "Proposal draft")
                              + f" for {lead.get('company_name') or lead.get('target_domain')}",
                    "recheck_after": (now + timedelta(days=365)).isoformat()})
                if not row:
                    out["not_recorded"] = out.get("not_recorded", 0) + 1
                    continue
                try:
                    result = work(company, dept, charter, m, lead, now)
                except Exception as e:
                    log.error(f"[{dept['name']}] {kind} failed for meeting {m.get('id')}: {e}")
                    result = "failed"
                if row:
                    store.set_outcome(row["id"], company_id, result)
                out[result] = out.get(result, 0) + 1
        return out

    # ── before the call ──────────────────────────────────────────────────────

    def _prepare(self, company: dict, dept: dict, charter: Charter, meeting: dict,
                 lead: dict, now: datetime) -> str:
        team = self._team(dept)
        closer = team.get(charter.closer_role)
        if not closer:
            log.warning(f"[{dept['name']}] nobody takes meetings ({charter.closer_role})")
            return "no_closer"
        name = lead.get("company_name") or lead.get("target_domain") or "the lead"
        when = said_when(meeting, company.get("timezone"))
        known = self._known(company, dept, charter, team, lead, now)
        agent = self._agent(company, dept, closer)
        result, _ = agent._discovery_call_plan({
            "prospect": f"{name}\n\n{known}",
            "call_goal": (f"the call booked for {when}"
                          + (f" ({meeting['notes']})" if meeting.get("notes") else "")
                          + " - find out whether and how we can help them, and agree the "
                            "next step")})
        plan = (result or {}).get("content")
        if not plan:
            return "failed"
        who = closer.get("name") or "Sales"
        short = (f"*Call prep - {name}*\n{when}"
                 + (f" with {lead.get('name')}" if lead.get("name") else "")
                 + f"\nPrepared by {who} from what is on file and their own site. Anything "
                   "marked \"Needs your input\" is something nobody has recorded.")
        self._tell(company, short, f"{short}\n\n{plan}\n\n## What this is based on\n{known}",
                   kind="meeting_prep", meeting=meeting, title=f"Call prep - {name}")
        return "prepared"

    # ── after the call ───────────────────────────────────────────────────────

    def _propose(self, company: dict, dept: dict, charter: Charter, meeting: dict,
                 lead: dict, now: datetime) -> str:
        team = self._team(dept)
        closer = team.get(charter.closer_role)
        if not closer:
            return "no_closer"
        name = lead.get("company_name") or lead.get("target_domain") or "the lead"
        who = closer.get("name") or "Sales"
        when = said_when(meeting, company.get("timezone"))
        known = self._known(company, dept, charter, team, lead, now, research=False)
        brief = self._proposal_brief(company, who, name, known)
        problem, outline = brief.get("problem", ""), brief.get("solution_outline", "")
        to_confirm = [str(x).strip() for x in (brief.get("to_confirm") or []) if str(x).strip()][:8]
        asking = ("Nobody on the team was in the call. Tell me what they asked for and what "
                  "you agreed, and I will turn it into the proposal to send.")
        if not problem or not outline:
            # Nothing on file says what they need: a proposal now would be invented.
            short = (f"*After the call - {name}*\nThe call ({when}) should be over. Nothing "
                     f"on file says what {name} needs, so {who} has not drafted a proposal "
                     f"- one written now would be made up. {asking}")
            self._tell(company, short, short, kind="meeting_followup", meeting=meeting,
                       title=f"After the call - {name}")
            return "asked"
        agent = self._agent(company, dept, closer)
        # No lead_id: this is a draft for the founder. A deal opens, and the lead moves to
        # 'proposal', when a proposal is actually sent - not when one is drafted.
        result, _ = agent._write_proposal({
            "client": name, "problem": problem, "solution_outline": outline,
            "pricing_hint": ("We were not in the call. Anything agreed there - price, "
                             "scope, dates - is unknown: write [TO CONFIRM].")})
        draft = (result or {}).get("content")
        if not draft:
            return "failed"
        short = (f"*Proposal draft - {name}*\nThe call ({when}) should be over. {who} "
                 "drafted this from what is on file - their own words and what we say we "
                 "do. " + asking)
        if to_confirm:
            short += "\n\n*To confirm before it goes anywhere:*\n" + "\n".join(
                f"- {c}" for c in to_confirm)
        if (result or {}).get("unsourced_claims"):
            short += ("\n\n*Check:* the draft states things nothing on file supports - "
                      "they are marked in it.")
        self._tell(company, short, f"{short}\n\n{draft}", kind="meeting_followup",
                   meeting=meeting, title=f"Proposal draft - {name}")
        return "proposed"

    @staticmethod
    def _proposal_brief(company: dict, who: str, name: str, known: str) -> dict:
        system = (
            f"You are {who}, account executive at {company.get('name') or 'the company'}. A "
            f"call with {name} has just taken place. You were not in it. From what is on "
            "file below - their own messages, the pipeline notes, what our company says it "
            "does - write what a proposal can honestly start from:\n"
            "- problem: what they need, from THEIR words only. Empty if they never said.\n"
            "- solution_outline: what we would do for them, only from what is on file about "
            "us. Empty if nothing on file fits what they need.\n"
            "- to_confirm: what only someone who was in the call knows and a proposal "
            "depends on - what was agreed, the price, the scope, the dates.\n"
            'Return ONLY JSON: {"problem": "...", "solution_outline": "...", '
            '"to_confirm": ["..."]}'
        )
        try:
            from app.services.outreach.public_contacts import _ask
            raw = _ask(system, json.dumps({
                "what_is_on_file_about_them": known,
                "what_our_company_says_it_does": {
                    "description": str(company.get("description") or "")[:1500],
                    "from_its_site": str(company.get("knowledge") or "")[:2500]},
            }, ensure_ascii=False, default=str)[:20000])
        except Exception as e:
            log.warning(f"proposal brief call failed: {e}")
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        return {"problem": " ".join(str(raw.get("problem") or "").split())[:1200],
                "solution_outline": " ".join(str(raw.get("solution_outline") or "").split())[:1500],
                "to_confirm": raw.get("to_confirm") if isinstance(raw.get("to_confirm"), list) else []}

    # ── shared ───────────────────────────────────────────────────────────────

    def _known(self, company: dict, dept: dict, charter: Charter, team: dict, lead: dict,
               now: datetime, *, research: bool = True) -> str:
        """Everything on file about this lead, as text: the pipeline, their own words, and
        (before a call) what their own site says today."""
        from app.repositories.conversation_repository import (ConversationRepository,
                                                              MessageRepository)

        facts = lead_facts(lead, now)
        lines = [f"Company: {facts['company'] or '(no name on file)'}"
                 + (f" | site {facts['domain']}" if facts["domain"] else "")
                 + f" | stage {facts['status']}"]
        if facts["contact"]:
            lines.append(f"Contact: {facts['contact']}"
                         + (f" ({facts['contact_title']})" if facts["contact_title"] else ""))
        if lead.get("notes"):
            lines.append(f"Pipeline notes:\n{str(lead['notes'])[:1200]}")
        try:
            convo = ConversationRepository().for_lead(company["id"], lead["id"], create=False)
            if convo:
                messages = MessageRepository().thread(company["id"], convo["id"], limit=12)
                if messages:
                    lines.append("What has been said, oldest first:\n"
                                 + MessageRepository.as_transcript(messages)[:3000])
        except Exception as e:
            log.debug(f"thread unavailable for lead {lead.get('id')}: {e}")
        researcher = team.get(charter.research_role)
        if research and researcher:
            lines.append("What their own site says today:\n"
                         + self.loop._research(company, dept, researcher, [facts])[:3000])
        return "\n\n".join(lines)

    @staticmethod
    def _team(dept: dict) -> dict:
        from app.repositories.agent_repository import AgentRepository
        return {n.get("role"): n for n in AgentRepository().get_by_department(dept["id"]) or []}

    @staticmethod
    def _agent(company: dict, dept: dict, node: dict):
        from app.agents.registry import agent_for

        agent = agent_for(company["id"], {k: v for k, v in node.items() if k != "department"})
        # Unattended: may prepare, may not act, may not reach outside its department.
        agent._restricted = True
        agent._drafts_allowed = True
        agent._human_departments = [str(dept["id"])]
        return agent

    @staticmethod
    def _lead(company_id: str, lead_id) -> dict | None:
        from app.db.client import supabase
        rows = (supabase.table("leads").select("*").eq("id", str(lead_id))
                .eq("company_id", company_id).limit(1).execute().data or [])
        return rows[0] if rows else None

    @staticmethod
    def _tell(company: dict, short: str, full: str, *, kind: str, meeting: dict,
              title: str) -> None:
        from app.services.social.digest_delivery import deliver, titled

        # The pipeline's meeting id, not the calendar item's: the generic brief Alex writes
        # two hours before any meeting is keyed on the calendar item and is a separate thing.
        deliver(company["id"], company, short, header="", subject=titled(company, title),
                kind=kind, subject_id=str(meeting["id"]), chat_title=title,
                broadcast=False, chat_body=full)
