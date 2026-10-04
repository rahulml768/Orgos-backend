"""A department runs itself: its watcher notices, its director decides, its team acts.

    watcher (a query, no model)
        -> something found that the director has not already decided about
        -> director wakes, sees the facts and the work already running, and decides:
           ignore (with a reason) | fold into existing work | start new work | take to Alex
        -> the decision is recorded (department_signals) - that record is what stops the
           same twelve leads waking them every half hour
        -> work they start is run by the director's own team, now, as drafts and approvals
        -> the founder hears about it in one message, in the plan's own conversation

WHAT THE MODEL DECIDES AND WHAT CODE DECIDES. The director's judgement is a model's: which
leads are worth it, whether this belongs in existing work, what to call it. Everything that
bounds it is code: how often a director may wake, how much they may start in a week, which
leads they may act on (only ones the watcher found), which initiative they may add to (only
ones that exist), and what the run may touch (restricted - drafts and approvals only, own
department only). A decision outside those limits is not followed; it is recorded as what it
was turned into, with the reason.

Escalations are recorded but not yet read by Alex - that is the next piece.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.departments.charters import Charter, charter_for
from app.services.departments.watchers import STALE_PIPELINE, stale_pipeline

log = get_logger(__name__)

DECISIONS = ("ignore", "existing", "new", "escalate")
#: When the director gave no recheck date of their own.
_DEFAULT_RECHECK_DAYS = {"ignore": 7, "existing": 3, "new": 3, "escalate": 3, "capped": 2}
_MAX_RECHECK_DAYS = 30


# ── what code decides ───────────────────────────────────────────────────────

def should_wake(found_ids: list[str], last: dict | None, now: datetime) -> tuple[bool, str]:
    """Is there anything the director has not already decided about?

    Yes when nothing was ever decided, when a lead appears that the last decision never saw,
    or when the director's own date for looking again has come. Otherwise the last decision
    stands, however many times the watcher runs.
    """
    if not found_ids:
        return False, "nothing found"
    if not last:
        return True, "first time this was seen"
    unseen = set(found_ids) - set(last.get("subject_ids") or [])
    if unseen:
        return True, f"{len(unseen)} not seen by the last decision"
    recheck = last.get("recheck_after")
    try:
        due = datetime.fromisoformat(str(recheck).replace("Z", "+00:00")) if recheck else None
    except ValueError:
        due = None
    if due and now >= due:
        return True, "the director's own recheck date has come"
    return False, "already decided, nothing new"


def validated_decision(raw: dict, found: list[dict], initiatives: dict[str, dict], *,
                       max_leads: int, new_left: int, active_count: int,
                       max_active: int) -> dict:
    """The director's decision, held to what code allows. Never raises.

    - only one of the four decisions; anything else is 'ignore' with the reason saying so
    - leads acted on must be ones the watcher found, at most `max_leads`
    - 'existing' must name an initiative that is active right now
    - 'new' past the weekly limit, or with five initiatives already running, becomes
      'capped' - recorded, not followed
    - work with no leads to act on is not work: it becomes 'ignore'
    """
    raw = raw if isinstance(raw, dict) else {}
    found_ids = [f["id"] for f in found]
    decision = str(raw.get("decision") or "").strip().lower()
    reason = " ".join(str(raw.get("reason") or "").split())[:1000]
    if decision not in DECISIONS:
        return {"decision": "ignore", "acted_on": [], "reason":
                f"No usable decision came back ({decision or 'empty'}); nothing was started."}

    chosen = [str(i) for i in (raw.get("lead_ids") or []) if str(i) in found_ids]
    chosen = list(dict.fromkeys(chosen))[:max(1, max_leads)]
    out = {"decision": decision, "reason": reason, "acted_on": chosen,
           "name": " ".join(str(raw.get("name") or "").split())[:120],
           "outcome": " ".join(str(raw.get("outcome") or "").split())[:600]}
    try:
        days = float(raw.get("recheck_in_days"))
        out["recheck_in_days"] = max(1.0, min(days, _MAX_RECHECK_DAYS))
    except (TypeError, ValueError):
        out["recheck_in_days"] = float(_DEFAULT_RECHECK_DAYS.get(decision, 3))

    if decision in ("new", "existing") and not chosen:
        out.update(decision="ignore", acted_on=[],
                   reason=(reason + " " if reason else "")
                   + "(No lead from the list was chosen, so nothing was started.)")
        return out
    if decision == "existing":
        target = str(raw.get("initiative_id") or "")
        if target not in initiatives:
            # Not one that is running. Rather than invent a home for it, it is new work -
            # and so held to the same limits as any other new work, below.
            decision = out["decision"] = "new"
        else:
            out["initiative_id"] = target
    if decision == "new":
        if new_left <= 0:
            out.update(decision="capped", reason=(reason + " " if reason else "")
                       + "(Not started: the department has used this week's limit on new work.)")
        elif active_count >= max_active:
            out.update(decision="capped", reason=(reason + " " if reason else "")
                       + f"(Not started: {max_active} initiatives are already running.)")
        elif not out["name"]:
            out["name"] = "Recover stalled leads"
    return out


def waiting_on_founder(company_id: str) -> set[str]:
    """Leads with a follow-up already waiting for the founder's approval."""
    try:
        from app.db.client import supabase
        # Asked directly: the repository's list stops at 100, and a lead past that line
        # would look free to email again.
        rows = (supabase.table("approvals").select("type,payload")
                .eq("company_id", company_id).eq("status", "pending")
                .eq("type", "outreach_email").execute().data or [])
    except Exception as e:
        # Unknown is not "none": acting without this could queue a second email to the
        # same person, so the department does nothing this tick instead.
        raise RuntimeError(f"pending approvals unreadable: {e}") from e
    return {str((r.get("payload") or {}).get("lead_id")) for r in rows
            if r.get("type") == "outreach_email" and (r.get("payload") or {}).get("lead_id")}


def uncovered(chosen: list[str], approvals: list[dict]) -> list[str]:
    """The chosen leads with no follow-up waiting for the founder's approval."""
    queued = {str((a.get("payload") or {}).get("lead_id") or "") for a in approvals
              if a.get("type") == "outreach_email"}
    return [lead_id for lead_id in chosen if lead_id not in queued]


def brief_for(found: list[dict], chosen: list[str]) -> str:
    """The leads the team is handed, exactly as the pipeline has them."""
    by_id = {f["id"]: f for f in found}
    lines = []
    for lead_id in chosen:
        f = by_id[lead_id]
        bits = [f"lead_id {f['id']}", f"company {f['company'] or '(no name on file)'}"]
        if f["domain"]:
            bits.append(f"site {f['domain']}")
        bits.append(f"stage {f['status']}, quiet {f['days_quiet']} days")
        if f["contact"]:
            bits.append(f"contact {f['contact']}" + (f" ({f['contact_title']})" if f["contact_title"] else ""))
        bits.append(f"email {f['email']}" if f["email"] else "no email on file")
        if f["email"] and f["email_verified"] is not True:
            bits.append("address not verified")
        if f["notes"]:
            bits.append(f"notes: {f['notes']}")
        lines.append("- " + " | ".join(bits))
    return "\n".join(lines)


# ── the loop ────────────────────────────────────────────────────────────────

class DepartmentLoop:

    def run_for_all_companies(self) -> dict:
        from app.repositories.company_repository import CompanyRepository
        counts: dict[str, int] = {}
        for company in CompanyRepository().get_all():
            try:
                result = self.run_for_company(company["id"], company=company)
                for key, value in result.items():
                    if isinstance(value, int):
                        counts[key] = counts.get(key, 0) + value
            except Exception as exc:
                counts["failed"] = counts.get("failed", 0) + 1
                log.warning(f"department loop failed for {company.get('id')}: {exc}")
        return counts

    def run_for_company(self, company_id: str, *, company: dict | None = None,
                        now: datetime | None = None) -> dict:
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.department_repository import DepartmentRepository
        from app.repositories.department_signal_repository import SignalStoreMissing
        from app.services.company.guardrail_service import GuardrailService

        guardrails = GuardrailService().get_guardrails(company_id)
        if not guardrails.get("monitoring_enabled", True):
            return {"skipped": 1}
        now = now or datetime.now(timezone.utc)
        out: dict[str, int] = {}
        for dept in DepartmentRepository().get_by_company(company_id) or []:
            charter = charter_for(dept.get("name"))
            if not charter or dept.get("is_temporary"):
                continue
            try:
                company = company or CompanyRepository().get_by_id(company_id)
                result = self._department(company, dept, charter, guardrails, now)
            except SignalStoreMissing:
                # Without a memory a director would be woken by the same leads every tick.
                # Nothing runs until the table exists; said loudly, because the symptom
                # is silence.
                log.error("department loop is OFF: migrations/124_department_signals.sql "
                          "has not been run")
                return {"no_memory": 1}
            out[result] = out.get(result, 0) + 1
        return out

    # ── one department ───────────────────────────────────────────────────────

    def _department(self, company: dict, dept: dict, charter: Charter,
                    guardrails: dict, now: datetime) -> str:
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        from app.repositories.initiative_repository import MAX_ACTIVE, InitiativeRepository

        company_id = company["id"]
        caps = {**{"max_wakes_per_day": 4, "max_new_initiatives_per_week": 2,
                   "max_leads_per_recovery": 10},
                **(guardrails.get("department_autonomy") or {})}
        after_days = float(guardrails.get("sales_stale_after_days") or 5)

        # A lead whose follow-up is waiting for the founder's approval is not stalled on
        # Sales - the next move is the founder's. Measured: three minutes after queueing
        # follow-ups for three leads, a new stalled lead woke the director, who picked the
        # three again and queued a second follow-up for each. A draft is not contact, so the
        # lead still looked quiet; what it was waiting on is here, not in the lead row.
        waiting = waiting_on_founder(company_id)
        found = [f for f in stale_pipeline(company_id, now, after_days) if f["id"] not in waiting]
        store = DepartmentSignalRepository()
        last = store.latest(company_id, dept["name"], STALE_PIPELINE)
        wake, why = should_wake([f["id"] for f in found], last, now)
        if not wake:
            return "quiet" if not found else "remembered"
        woken_today = store.count_since(company_id, dept["name"], now - timedelta(days=1))
        if woken_today >= int(caps["max_wakes_per_day"]):
            log.info(f"[{dept['name']}] not woken: {woken_today} wakes in the last day")
            return "wake_capped"

        director = self._director(dept, charter)
        if not director:
            log.warning(f"[{dept['name']}] has no director to wake")
            return "no_director"

        repo = InitiativeRepository()
        active = repo.with_steps(company_id)
        initiatives = {str(i["id"]): i for i in active}
        new_used = store.count_since(company_id, dept["name"], now - timedelta(days=7),
                                     decision="new")
        new_left = int(caps["max_new_initiatives_per_week"]) - new_used
        log.info(f"[{dept['name']}] waking {director.get('name')}: {len(found)} quiet lead(s) - {why}")

        raw = self._decide(company, dept, charter, director, found, active, after_days,
                           int(caps["max_leads_per_recovery"]), new_left)
        decision = validated_decision(raw, found, initiatives,
                                      max_leads=int(caps["max_leads_per_recovery"]),
                                      new_left=new_left, active_count=len(active),
                                      max_active=MAX_ACTIVE)

        step = None
        if decision["decision"] in ("new", "existing"):
            step = self._open_step(company_id, dept, decision, found, now)
            if not step:
                decision.update(decision="ignore", reason=decision["reason"]
                                + " (The work could not be recorded, so it was not started.)")

        row = store.record({
            "company_id": company_id, "department": dept["name"], "kind": STALE_PIPELINE,
            "subject_ids": [f["id"] for f in found],
            "payload": {"found": found, "woke_because": why, "after_days": after_days,
                        "director": director.get("name"), "raw_decision": raw},
            "decision": decision["decision"], "reason": decision["reason"] or None,
            "acted_on": decision["acted_on"],
            "initiative_id": (step or {}).get("initiative_id"),
            "recheck_after": (now + timedelta(days=decision["recheck_in_days"])).isoformat(),
        })
        log.info(f"[{dept['name']}] {director.get('name')} decided {decision['decision']}: "
                 f"{decision['reason'][:160]}")
        if step and row:
            self._work(company, dept, charter, director, decision, found, step, row)
        return decision["decision"]

    @staticmethod
    def _director(dept: dict, charter: Charter) -> dict | None:
        from app.repositories.agent_repository import AgentRepository

        nodes = AgentRepository().get_by_department(dept["id"]) or []
        return (next((n for n in nodes if n.get("node_type") == "director"), None)
                or next((n for n in nodes if (n.get("role") or "") == charter.director_role), None))

    # ── the director's judgement ─────────────────────────────────────────────

    def _decide(self, company: dict, dept: dict, charter: Charter, director: dict,
                found: list[dict], active: list[dict], after_days: float,
                max_leads: int, new_left: int) -> dict:
        running = [{"initiative_id": str(i["id"]), "name": i.get("name"),
                    "target_date": i.get("target_date"), "outcome": i.get("outcome"),
                    "steps": [{"title": s.get("title"), "owner": s.get("owner"),
                               "status": s.get("status"), "due": s.get("due_date")}
                              for s in (i.get("steps") or [])]}
                   for i in active]
        name = director.get("name") or "the director"
        role = (director.get("role") or charter.director_role).replace("_", " ")
        system = (
            f"You are {name}, {role} at {company.get('name') or 'the company'}.\n\n"
            f"{charter.text()}\n\n"
            "Nobody asked you to look at this. A check on your department's own numbers found "
            f"open leads with no activity for {after_days:g} days or more, and you are deciding "
            "what, if anything, your department does about it. Choose exactly one:\n"
            "- ignore: nothing here is worth your team's time now. Say why.\n"
            "- existing: it belongs inside work that is already running - give that "
            "initiative_id.\n"
            "- new: it deserves a piece of work of its own - name it, and say what done looks "
            "like.\n"
            "- escalate: it needs a decision above your department - money, another "
            "department, or what the company is trying to achieve.\n"
            f"Choose the leads worth acting on by their id, at most {max_leads}; leaving a lead "
            "out is a decision too, so say why in your reason. "
            + ("Your department has already started as much new work this week as it may, so "
               "'new' will not be followed. "
               if new_left <= 0 else "")
            + "Nothing your team does here can send, publish or spend - every message to a "
            "lead waits for the founder's approval. Say in how many days you want to look "
            "again if nothing new appears. Judge only from the facts below; a fact that is "
            "not there is unknown.\n"
            'Return ONLY JSON: {"decision": "...", "reason": "...", "lead_ids": ["..."], '
            '"initiative_id": "...", "name": "...", "outcome": "...", "recheck_in_days": 3}'
        )
        user = json.dumps({"quiet_leads": found, "work_already_running": running},
                          ensure_ascii=False, default=str)
        try:
            from app.services.outreach.public_contacts import _ask
            return _ask(system, user[:30000])
        except Exception as e:
            log.warning(f"[{dept['name']}] decision call failed: {e}")
            return {}

    # ── the work it starts ───────────────────────────────────────────────────

    @staticmethod
    def _open_step(company_id: str, dept: dict, decision: dict, found: list[dict],
                   now: datetime) -> dict | None:
        """Record the work before it runs, as in progress, so nothing else picks it up."""
        from app.repositories.initiative_repository import InitiativeRepository

        repo = InitiativeRepository()
        count = len(decision["acted_on"])
        step = {"title": f"Follow up {count} stalled lead{'s' if count != 1 else ''}",
                "owner": dept["name"], "due_date": now.date().isoformat(),
                "status": "in_progress", "brief": brief_for(found, decision["acted_on"])}
        initiative_id = decision.get("initiative_id")
        if not initiative_id:
            existing = repo.find_by_name(company_id, decision["name"])
            if existing:
                initiative_id = str(existing["id"])
            else:
                row = repo.create(company_id, name=decision["name"],
                                  outcome=decision.get("outcome") or None,
                                  target_date=(now + timedelta(days=7)).date().isoformat())
                if not row:
                    return None
                initiative_id = str(row["id"])
        if not repo.add_steps(initiative_id, company_id, [step]):
            return None
        created = [s for s in repo.steps_for([initiative_id]).get(initiative_id, [])
                   if s.get("title") == step["title"] and s.get("status") == "in_progress"]
        if not created:
            return None
        newest = max(created, key=lambda s: str(s.get("updated_at") or ""))
        init = next((i for i in repo.active(company_id) if str(i["id"]) == initiative_id), {})
        return {**newest, "initiative_id": initiative_id, "brief": step["brief"],
                "initiative_name": init.get("name") or decision["name"]}

    def _work(self, company: dict, dept: dict, charter: Charter, director: dict,
              decision: dict, found: list[dict], step: dict, signal: dict) -> str:
        """The director decided; the team does it - in an order code sets.

        The director's choice of WHICH leads and WHY is the director's. How the work runs
        is not left to a model, because each time it was, a different part went missing:
        - the director handed one lead per hand-off and the repeat guard dropped the rest
          (research for one lead of three, no follow-up for any);
        - the researcher, asked to research every account, called no research tool at all
          and reported that it had, describing search results that never existed;
        - the writer, given four leads, queued two and stopped.
        So: the research TOOL runs once per lead, called here rather than asked for; the
        writer drafts with that research in hand; and any lead still without a follow-up
        gets one more pass with only those leads in front of it.
        """
        from app.repositories.agent_repository import AgentRepository
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        from app.repositories.initiative_repository import InitiativeRepository
        from app.services.company.initiative_runner import InitiativeRunner

        company_id = company["id"]
        started = datetime.now(timezone.utc)
        team = {n.get("role"): n for n in AgentRepository().get_by_department(dept["id"]) or []}
        researcher, writer = team.get(charter.research_role), team.get(charter.outreach_role)
        by_id = {f["id"]: f for f in found}
        chosen = decision["acted_on"]
        reachable = [i for i in chosen if by_id[i]["email"]]
        no_address = [by_id[i]["company"] or i for i in chosen if not by_id[i]["email"]]
        why_now = (f"{director.get('name')}, your director, decided this needs doing: "
                   f"{decision['reason']}")
        sender = self._sender(company)

        outputs, makers, failed = [], [], False
        research = ""
        if researcher:
            research = self._research(company, dept, researcher, [by_id[i] for i in chosen])
            outputs.append(f"## From {researcher.get('name')} "
                           f"({(researcher.get('role') or '').replace('_', ' ')})\n\n{research}")
            makers.append(researcher.get("name"))

        approvals: list[dict] = []
        if not writer:
            failed = True
            outputs.append(f"Nobody in {dept['name']} writes outreach ({charter.outreach_role}).")
        elif reachable:
            todo = list(reachable)
            for attempt in range(2):
                written = self._specialist(company, dept, charter, writer, (
                    f"{why_now}\n\nTHE LEADS, exactly as the pipeline has them:\n"
                    f"{brief_for(found, todo)}"
                    + (f"\n\nWHAT RESEARCH FOUND:\n{research}" if research else "")
                    + f"\n\nThere are {len(todo)} lead(s) above. For EACH one, write a short "
                    "follow-up that picks up where things stopped - from the pipeline notes "
                    "and the research only; nothing they do not say, and nothing that goes "
                    "against what the lead told us. It goes from the founder's own mailbox, "
                    f"so it is signed {sender}. Mention no link, file, attachment or document "
                    "you do not actually have - offer to send it instead. Queue each with its "
                    "own "
                    "send_outreach_email call, passing that lead's lead_id, to, subject and "
                    f"body. That is {len(todo)} send_outreach_email call(s). Each one waits "
                    "for the founder's approval; nothing is sent. Report per lead what you "
                    "queued."))
                if written is None:
                    failed = True
                    break
                outputs.append(f"## From {writer.get('name')} "
                               f"({(writer.get('role') or '').replace('_', ' ')})"
                               + (" - second pass" if attempt else "") + f"\n\n{written}")
                if writer.get("name") not in makers:
                    makers.append(writer.get("name"))
                approvals = InitiativeRunner._approvals_since(company_id, started)
                todo = uncovered(reachable, approvals)
                if not todo:
                    break
                log.info(f"[{dept['name']}] {len(todo)} lead(s) still without a follow-up - "
                         "one more pass with only those")

        output = "\n\n".join(outputs).strip()
        approvals = InitiativeRunner._approvals_since(company_id, started)
        missing = uncovered(reachable, approvals)
        if failed:
            status, why = "blocked", ("The team's run broke before it produced the work - "
                                      "it can be run again.")
        elif missing or no_address:
            # Done is a fact about the leads, not about the run finishing: a follow-up
            # waiting for the founder for every lead acted on.
            status = "blocked"
            parts = []
            if missing:
                parts.append(f"no follow-up is waiting for {len(missing)} of {len(reachable)}: "
                             + ", ".join(by_id[m]["company"] or m for m in missing))
            if no_address:
                parts.append("no email on file for " + ", ".join(no_address))
            why = "; ".join(parts)
            why = why[0].upper() + why[1:]
        else:
            status, why = "done", None
        InitiativeRepository().set_step_status(step["id"], company_id, status, why)
        DepartmentSignalRepository().set_outcome(signal["id"], company_id, status,
                                                 (why + "\n\n" if why else "") + output[:1000])
        self._tell(company, dept, director, decision, found, step, output, failed, approvals,
                   missing=[by_id[m]["company"] or m for m in missing] + no_address,
                   makers=makers)
        return status

    @staticmethod
    def _sender(company: dict) -> str:
        """Who the follow-ups are signed by: the founder, whose mailbox sends them."""
        try:
            from app.repositories.user_repository import UserRepository
            user = UserRepository().get_by_user_id(company.get("owner_id") or "") or {}
            name = " ".join(p for p in (user.get("first_name"), user.get("last_name")) if p)
        except Exception as e:
            log.debug(f"founder's name unavailable for signing: {e}")
            name = ""
        where = company.get("name") or ""
        return f"{name}, {where}".strip(", ") if name else (
            f"by the founder of {where}" if where else "by the founder")

    @staticmethod
    def _research(company: dict, dept: dict, node: dict, leads: list[dict]) -> str:
        """The research tool, run once per lead - called, not asked for."""
        from app.agents.registry import agent_for

        agent = agent_for(company["id"], {k: v for k, v in node.items() if k != "department"})
        agent._restricted = True
        agent._drafts_allowed = True
        agent._human_departments = [str(dept["id"])]
        parts = []
        for lead in leads:
            name = lead["company"] or lead["domain"] or lead["id"]
            try:
                result, _ = agent._research_prospect(
                    {"company_name": name, "domain": lead["domain"],
                     "focus": "what has happened since we were last in touch"})
            except Exception as e:
                log.warning(f"[{dept['name']}] research failed for {name}: {e}")
                result = {"message": f"Research could not be run: {str(e)[:120]}"}
            body = (result.get("content") or result.get("message")
                    or result.get("error") or "Nothing came back.")
            parts.append(f"### {name} (lead_id {lead['id']})\n{body}")
        return "\n\n".join(parts)

    @staticmethod
    def _specialist(company: dict, dept: dict, charter: Charter, node: dict,
                    task: str) -> str | None:
        """One teammate's run, unattended. Their output, or None when the run broke."""
        from app.agents.job_file import JobFile
        from app.agents.registry import agent_for

        agent = agent_for(company["id"], {k: v for k, v in node.items() if k != "department"})
        # Unattended: may prepare and ask, may not act; may not reach outside its department.
        agent._restricted = True
        agent._drafts_allowed = True
        agent._human_departments = [str(dept["id"])]
        agent._job = JobFile.open(task, requested_by=(
            f"the {dept['name']} director's own decision - nobody asked"))
        try:
            result = agent.run(task, context=charter.text())
        except Exception as e:
            log.warning(f"[{dept['name']}] {node.get('role')} run failed: {e}")
            return None
        out = (result.get("output") or "").strip()
        return None if result.get("failed") or not out else out

    @staticmethod
    def _tell(company: dict, dept: dict, director: dict, decision: dict, found: list[dict],
              step: dict, output: str, failed: bool, approvals: list[dict],
              missing: list[str] | None = None, makers: list[str] | None = None) -> None:
        """One message, in Alex's thread for this initiative - not a message from each agent."""
        from app.services.social.digest_delivery import deliver, titled

        who = director.get("name") or f"{dept['name']} director"
        lines = [f"*{dept['name']} noticed {len(found)} open lead"
                 f"{'s' if len(found) != 1 else ''} gone quiet*",
                 f"{who} decided to act on {len(decision['acted_on'])}: {decision['reason']}",
                 f"Under: {step.get('initiative_name')}"
                 + (f" - done by {', '.join(m for m in makers if m)}" if makers else "")]
        if failed:
            lines += ["", "The team's run broke before it produced anything. Nothing was "
                          "prepared; it can be run again."]
        if approvals:
            lines += ["", "*Waiting for your yes* - nothing goes out until you approve:"]
            lines += [f"- {a.get('title')}" for a in approvals[:10]]
        elif not failed:
            lines += ["", "Nothing is waiting for your approval from this."]
        if missing and not failed:
            lines += ["", f"*No follow-up prepared for:* {', '.join(missing)}. {who} will look "
                          "at these again when the pipeline is next checked."]
        short = "\n".join(lines)
        full = short + (f"\n\n{output}" if output and not failed else "")
        deliver(company["id"], company, short, header="",
                subject=titled(company, f"{dept['name']}: {step.get('title')}"),
                kind="initiative", subject_id=str(step.get("initiative_id")),
                chat_title=step.get("initiative_name"), broadcast=False, chat_body=full)
