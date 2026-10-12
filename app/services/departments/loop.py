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

The director decides per lead - act, wait, or ask Alex - so one lead that needs a decision
above Sales does not get swept into the follow-ups for the rest. A lead for Alex becomes a
request Alex reads in his context and answers with resolve(kind=department_request); the
answer wakes the director again.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.departments.charters import Charter, charter_for
from app.services.departments.watchers import STALE_PIPELINE, stale_pipeline
from app.services.departments.outcomes import follow_up_state

log = get_logger(__name__)

DECISIONS = ("ignore", "existing", "new", "escalate")
#: When the director gave no recheck date of their own.
_DEFAULT_RECHECK_DAYS = {"ignore": 7, "existing": 3, "new": 3, "escalate": 3, "capped": 2}
_MAX_RECHECK_DAYS = 30
#: How long one play may spend writing before the leads still uncovered wait for the next
#: look. Under the heartbeat's fifteen-minute limit for an agent step.
PLAY_BUDGET = timedelta(minutes=10)


# ── what code decides ───────────────────────────────────────────────────────

def _when(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def should_wake(found_ids: list[str], last: dict | None, now: datetime,
                answer: dict | None = None) -> tuple[bool, str]:
    """Is there anything the director has not already decided about?

    Yes when nothing was ever decided, when a lead appears that the last decision never saw,
    when Alex has answered something they raised since they last decided, or when the
    director's own date for looking again has come. Otherwise the last decision stands,
    however many times the watcher runs.
    """
    if not found_ids:
        return False, "nothing found"
    if not last:
        return True, "first time this was seen"
    # Answering sets the request's recheck date to the moment of the answer. Read off
    # the request itself, not the latest row: measured, a decision recorded after the
    # request was raised hid Alex's answer, and the director slept on it.
    answered_at = _when((answer or {}).get("recheck_after"))
    last_at = _when(last.get("created_at"))
    if answered_at and last_at and answered_at > last_at:
        return True, "Alex answered what they raised"
    unseen = set(found_ids) - set(last.get("subject_ids") or [])
    if unseen:
        return True, f"{len(unseen)} not seen by the last decision"
    # A decision a limit stopped from starting was never carried out, so it is not one to
    # sleep on until its recheck date: measured, the first follow-up the pipeline owed was
    # "capped" by a miscounted limit and would have waited three days. Looking again is
    # bounded by the daily wake cap, which a capped decision counts against.
    if last.get("decision") == "capped":
        return True, "the last decision was not started - a limit stopped it"
    due = _when(last.get("recheck_after"))
    if due and now >= due:
        return True, "the director's own recheck date has come"
    return False, "already decided, nothing new"


LEAD_ACTIONS = ("act", "wait", "ask_alex")


def normalize_triage(raw: dict, found_ids: list[str]) -> dict:
    """The director's per-lead calls, turned into one decision code can bound.

    WHY PER LEAD. Asked for one decision about the whole list, the director took a lead
    asking for 40% off into its own follow-up three times out of three - the charter said
    money was Alex's, and a single verdict for seven leads had no place to say so for one
    of them. Asked lead by lead, "this one needs Alex" is one of three answers for each.

    act      - Sales moves now          -> the work (new or existing initiative)
    wait     - not now, and why         -> recorded, nothing done
    ask_alex - needs a decision above Sales -> a request to Alex, nothing drafted
    A lead it did not answer for is a wait, said so.
    """
    raw = raw if isinstance(raw, dict) else {}
    per: dict[str, dict] = {}
    for item in raw.get("leads") or []:
        if not isinstance(item, dict):
            continue
        lead_id = str(item.get("id") or "")
        action = str(item.get("action") or "").strip().lower()
        if lead_id in found_ids and action in LEAD_ACTIONS and lead_id not in per:
            per[lead_id] = {"action": action,
                            "why": " ".join(str(item.get("why") or "").split())[:300]}
    act = [i for i in found_ids if per.get(i, {}).get("action") == "act"]
    ask = [{"id": i, "why": per[i]["why"]} for i in found_ids
           if per.get(i, {}).get("action") == "ask_alex"]
    wait = [{"id": i, "why": per[i]["why"] if i in per else "not answered for"}
            for i in found_ids if per.get(i, {}).get("action", "wait") == "wait"]
    home = str(raw.get("home") or "").strip().lower()
    decision = ("existing" if home == "existing" else "new") if act else (
        "escalate" if ask else "ignore")
    reason = " ".join(str(raw.get("reason") or "").split()) or "; ".join(
        f"{w['why']}" for w in (ask or wait) if w.get("why"))
    return {**raw, "decision": decision, "lead_ids": act, "ask": ask, "wait": wait,
            "reason": reason, "question": " ".join(str(raw.get("question_for_alex") or "").split())}


def ask_text(decision: dict, found: list[dict]) -> str:
    """What a department is asking Alex, lead by lead - the request Alex reads."""
    by_id = {f["id"]: f for f in found}
    lines = [f"{(by_id.get(a['id']) or {}).get('company') or a['id']}: {a['why'] or 'needs a decision above Sales'}"
             for a in decision.get("ask") or []]
    question = decision.get("question") or ""
    return ((question + " - " if question else "") + " | ".join(lines))[:1000]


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
           "outcome": " ".join(str(raw.get("outcome") or "").split())[:600],
           "ask": [a for a in (raw.get("ask") or []) if a.get("id") in found_ids],
           "wait": [w for w in (raw.get("wait") or []) if w.get("id") in found_ids],
           "question": str(raw.get("question") or "")[:600]}
    if decision == "escalate":
        out["acted_on"] = [a["id"] for a in out["ask"]]
        out["reason"] = ask_text(out, found) or reason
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


_CLOSED = ("won", "converted", "lost", "disqualified")


def results_of(row: dict, leads_now: dict[str, dict], approvals: list[dict]) -> dict:
    """What happened to the leads one decision acted on. Pure - rows in, counts out.

    Per lead: what became of its follow-up (approved, rejected by the founder, still
    waiting, or never queued) and where it stands in the pipeline now against where it was
    when the director picked it. Counted, never judged: whether a reply was a good one is
    the director's call the next time they look.
    """
    from app.repositories.lead_repository import STAGE_ORDER

    then = {f["id"]: f for f in ((row.get("payload") or {}).get("found") or [])
            if isinstance(f, dict) and f.get("id")}
    latest: dict[str, dict] = {}
    for a in sorted(approvals or [], key=lambda a: str(a.get("created_at") or "")):
        lead_id = str((a.get("payload") or {}).get("lead_id") or "")
        if a.get("type") == "outreach_email" and lead_id:
            latest[lead_id] = a
    replied_at = STAGE_ORDER["replied"]
    counts = {"acted_on": 0, "approved": 0, "rejected": 0, "waiting for approval": 0,
              "never queued": 0, "moved forward": 0, "replied": 0, "closed": 0}
    leads = []
    for lead_id in row.get("acted_on") or []:
        before = then.get(lead_id, {})
        now = leads_now.get(lead_id)
        a = latest.get(lead_id)
        follow_up = follow_up_state(a or {})
        stage_then = before.get("status") or "new"
        stage_now = (now or {}).get("status") or ("gone" if now is None else "new")
        counts["acted_on"] += 1
        counts[follow_up] = counts.get(follow_up, 0) + 1
        if STAGE_ORDER.get(stage_now, -1) > STAGE_ORDER.get(stage_then, -1):
            counts["moved forward"] += 1
        if (STAGE_ORDER.get(stage_now, -1) >= replied_at > STAGE_ORDER.get(stage_then, -1)):
            counts["replied"] += 1
        if stage_now in _CLOSED:
            counts["closed"] += 1
        leads.append({"company": before.get("company") or lead_id, "follow_up": follow_up,
                      "stage_then": stage_then, "stage_now": stage_now})
    return {"signal_id": row.get("id"), "department": row.get("department"),
            "kind": row.get("kind"),
            "decided_on": str(row.get("created_at") or "")[:10],
            "initiative_id": row.get("initiative_id"), "counts": counts, "leads": leads}


def measure(company_id: str, rows: list[dict]) -> list[dict]:
    """results_of for each decision, reading the leads and approvals they touched."""
    from app.db.client import supabase

    # Only work that ends in an email per lead is measured this way: follow-ups and first
    # emails. A call prep or a proposal draft is work too, but "was its email approved"
    # is not a question it has an answer to.
    rows = [r for r in rows if not r.get("kind") or r["kind"] == STALE_PIPELINE
            or r["kind"] in ("SALES_PROSPECT_BACKLOG", "SALES_PROSPECT_DISCOVERY")
            or str(r["kind"]).endswith("WEEKLY_REVIEW")]
    ids = sorted({i for r in rows for i in (r.get("acted_on") or [])})
    if not ids:
        return []
    leads = {str(l["id"]): l for l in (supabase.table("leads").select("id,status")
                                       .eq("company_id", company_id).in_("id", ids)
                                       .execute().data or [])}
    oldest = min(str(r.get("created_at") or "") for r in rows)
    approvals = (supabase.table("approvals").select("type,status,payload,created_at")
                 .eq("company_id", company_id).eq("type", "outreach_email")
                 .gte("created_at", oldest).execute().data or [])
    from app.services.outreach.sales_delivery_service import delivery_receipts
    approvals += delivery_receipts(company_id, since=oldest)
    return [results_of(r, leads, approvals) for r in rows]


def results_line(result: dict) -> str:
    """One line a person can read: what a department did and what came of it."""
    c = result["counts"]
    said = [f"{c[k]} {k}" for k in ("sent", "approved", "send failed", "expired", "rejected", "waiting for approval",
                                     "never queued") if c.get(k)]
    moved = [f"{c[k]} {k}" for k in ("moved forward", "replied", "closed") if c.get(k)]
    many = "s" if c["acted_on"] != 1 else ""
    # The weekly review's work is first emails to companies it found, not follow-ups.
    did, emails = ((f"approached {c['acted_on']} new prospect{many}", "first emails")
                   if (str(result.get("kind") or "").endswith("WEEKLY_REVIEW")
                       or result.get("kind") in ("SALES_PROSPECT_BACKLOG", "SALES_PROSPECT_DISCOVERY"))
                   else (f"followed up {c['acted_on']} stalled lead{many}", "follow-ups"))
    return (f"{result['department']} {did} on {result['decided_on']}: {emails} "
            + (", ".join(said) or "none")
            + "; in the pipeline since: " + (", ".join(moved) or "no lead has moved yet"))


def refusal_note(lead: dict, refusal: dict) -> str:
    """Why a lead's last draft was not queued, said to the writer trying again."""
    quoted = "; ".join(f'"{w}"' for w in refusal.get("what") or [])
    if refusal.get("kind") == "claims":
        return (f"\n- {lead['company'] or lead['id']}: it said {quoted} - nothing we have says "
                "that. Do not say it; say you will confirm and come back to them.")
    return f"\n- {lead['company'] or lead['id']}: it still had {quoted} - write it without the gap."


def last_follow_ups(company_id: str, lead_ids: list[str], *, include_direct=False) -> dict[str, dict]:
    """The latest decided follow-up to each lead: approved or turned down, and what the
    founder said when they turned it down."""
    if not lead_ids:
        return {}
    from app.db.client import supabase
    rows = (supabase.table("approvals").select("status,payload,feedback,reviewed_at,created_at")
            .eq("company_id", company_id).eq("type", "outreach_email")
            .in_("status", ["approved", "rejected", "executed", "sent"])
            .order("created_at").execute().data or [])
    if include_direct:
        from app.services.outreach.sales_delivery_service import delivery_receipts
        rows += delivery_receipts(company_id)
        rows.sort(key=lambda r: str(r.get("created_at") or ""))
    out: dict[str, dict] = {}
    wanted = set(lead_ids)
    for r in rows:
        lead_id = str((r.get("payload") or {}).get("lead_id") or "")
        if lead_id in wanted:
            state = follow_up_state(r)
            out[lead_id] = {"status": {"rejected": "turned down by the founder",
                                      "sent": "sent" if (r.get("payload") or {}).get("delivery_id") else "approved and sent",
                                      "approved": "approved; delivery not confirmed"}.get(state, state),
                            "on": str(r.get("reviewed_at") or r.get("created_at") or "")[:10],
                            "founder_said": (r.get("feedback") or "")[:300],
                            "subject": (r.get("payload") or {}).get("subject")}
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
              if a.get("type") == "outreach_email" and a.get("status") != "send failed"}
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
                        now: datetime | None = None,
                        department: str | None = None) -> dict:
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.department_repository import DepartmentRepository
        from app.repositories.department_signal_repository import SignalStoreMissing
        from app.services.company.guardrail_service import GuardrailService

        scope = None
        if department is not None:
            if not isinstance(department, str) or not department.strip():
                raise ValueError("Department scope must name exactly one department")
            scope = department.strip().casefold()
        guardrails = GuardrailService().get_guardrails(company_id)
        if not guardrails.get("monitoring_enabled", True):
            return {"skipped": 1}
        now = now or datetime.now(timezone.utc)
        out: dict[str, int] = {}
        for dept in DepartmentRepository().get_by_company(company_id) or []:
            # Filter before any watcher, employee, or meeting work. A Sales-only
            # local worker must not wake Marketing or a similarly named department.
            if scope is not None and str(dept.get("name") or "").strip().casefold() != scope:
                continue
            charter = charter_for(dept.get("name"))
            if (not charter or dept.get("is_temporary")
                    or dept.get("status", "active") != "active"):
                continue
            try:
                company = company or CompanyRepository().get_by_id(company_id)
                if charter.department == "Marketing":
                    # Its own watchers and its own play, on the same memory and the same
                    # bounds - see departments/marketing.
                    from app.services.departments.marketing import MarketingLoop
                    result = MarketingLoop(self).run(company, dept, charter, guardrails, now)
                else:
                    result = self._weekly_or_watch(company, dept, charter, guardrails, now)
            except SignalStoreMissing:
                # Without a memory a director would be woken by the same leads every tick.
                # Nothing runs until the table exists; said loudly, because the symptom
                # is silence.
                log.error("department loop is OFF: migrations/124_department_signals.sql "
                          "has not been run")
                return {"no_memory": 1}
            except Exception as e:
                # A failed review must not prevent the closer preparing today's calls.
                log.warning(f"[{dept.get('name')}] department review failed: {e}")
                result = "failed"
            out[result] = out.get(result, 0) + 1
            # Meetings the department has booked: prepared before, followed through after.
            # Only for a department with someone who takes meetings - the pipeline's
            # meetings are Sales', and a second department must not prepare them again.
            if not charter.closer_role:
                continue
            try:
                from app.services.departments.meetings import MeetingWork
                for key, value in MeetingWork(self).run(company, dept, charter, now).items():
                    out[key] = out.get(key, 0) + value
            except Exception as e:
                log.warning(f"[{dept.get('name')}] meeting work failed: {e}")
        return out

    # ── one department ───────────────────────────────────────────────────────

    def _weekly_or_watch(self, company: dict, dept: dict, charter: Charter,
                         guardrails: dict, now: datetime) -> str:
        """Review, replenish first-contact coverage, resume saved work, then watch.

        At most one work pass runs per tick.
        """
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        from app.services.departments.weekly import WeeklyReview

        weekly = WeeklyReview(self)
        due, why, answer = weekly.due(DepartmentSignalRepository(), company, dept, now)
        if due:
            return weekly.run(company, dept, charter, guardrails, now, why, answer)
        from app.services.departments.prospect_discovery import ProspectDiscovery
        discovered = ProspectDiscovery(weekly).run(company, dept, charter, guardrails, now)
        if discovered:
            return discovered
        resumed = weekly.resume_prospects(company, dept, charter, guardrails, now)
        if resumed:
            return resumed
        return self._department(company, dept, charter, guardrails, now)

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
        # The same holds for a lead taken to Alex: until he answers, the next move is his.
        # Measured: with Adatum's discount question still open, the director raised it a
        # second time, and Alex had the same request twice.
        store = DepartmentSignalRepository()
        waiting = waiting_on_founder(company_id) | {
            i for r in store.open_requests(company_id) if r.get("department") == dept["name"]
            for i in (r.get("acted_on") or [])}
        found = [f for f in stale_pipeline(company_id, now, after_days) if f["id"] not in waiting]
        last = store.latest(company_id, dept["name"], STALE_PIPELINE)
        try:
            answer = store.answered(company_id, dept["name"], STALE_PIPELINE)
        except Exception as e:
            log.warning(f"[{dept['name']}] Alex's answers unavailable: {e}")
            answer = None
        wake, why = should_wake([f["id"] for f in found], last, now, answer)
        if not wake:
            return "quiet" if not found else "remembered"
        # The cap is on waking the director about quiet leads - so only those wakes count.
        # Counting every signal let a morning of prospect discovery (five runs) spend the
        # day's budget, and the first follow-up the pipeline ever owed (Surfe, five days
        # quiet) was refused as "wake_capped" without the director ever seeing it.
        woken_today = store.count_since(company_id, dept["name"], now - timedelta(days=1),
                                        kinds=(STALE_PIPELINE,))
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
        # The same rule as the wake cap: the director's own new work, not every run the
        # department recorded as "new". Prospect discovery and backlog passes write that
        # decision too - 16 of them in one week - and the director, having started nothing,
        # was told it had used the week's allowance and its follow-ups were not started.
        new_used = store.count_since(company_id, dept["name"], now - timedelta(days=7),
                                     decision="new", kinds=(STALE_PIPELINE,))
        new_left = int(caps["max_new_initiatives_per_week"]) - new_used
        log.info(f"[{dept['name']}] waking {director.get('name')}: {len(found)} quiet lead(s) - {why}")

        # What came of their earlier moves, and what Alex said to anything they raised -
        # so a director deciding again is deciding with the results in front of them.
        try:
            recent = [{**r, "summary": results_line(r)} for r in
                      measure(company_id, store.recent_work(company_id, department=dept["name"]))]
        except Exception as e:
            log.warning(f"[{dept['name']}] earlier results unavailable: {e}")
            recent = []
        # What became of the last follow-up to each lead - a draft the founder turned down
        # is something the director has to see before choosing the lead again.
        try:
            direct = ((company.get("guardrails") or {}).get("sales_delivery") or {}).get("enabled") is True
            follow_ups = last_follow_ups(company_id, [f["id"] for f in found],
                                        **({"include_direct": True} if direct else {}))
            found = [{**f, "last_follow_up": follow_ups[f["id"]]} if f["id"] in follow_ups else f
                     for f in found]
        except Exception as e:
            log.warning(f"[{dept['name']}] last follow-ups unavailable: {e}")
        raw = self._decide(company, dept, charter, director, found, active, after_days,
                           int(caps["max_leads_per_recovery"]), new_left,
                           recent=recent, answer=answer)
        raw = normalize_triage(raw, [f["id"] for f in found])
        decision = validated_decision(raw, found, initiatives,
                                      max_leads=int(caps["max_leads_per_recovery"]),
                                      new_left=new_left, active_count=len(active),
                                      max_active=MAX_ACTIVE)

        # Alex's answer goes to whoever writes to the leads it was about - the director
        # read it, but the writer drafting the email is the one who has to stay inside it.
        if answer and set(answer.get("acted_on") or []) & set(decision["acted_on"]):
            decision["alex_said"] = {"about": [i for i in decision["acted_on"]
                                               if i in set(answer["acted_on"])],
                                     "asked": answer.get("reason") or "",
                                     "answer": answer.get("outcome_note") or ""}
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
        # Leads that need Alex get a request of their own, beside whatever work started.
        if decision["decision"] != "escalate" and decision["ask"]:
            self._ask_alex(company_id, dept, found, decision, now)
        if step and row:
            try:
                self._work(company, dept, charter, director, decision, found, step, row)
            except Exception as e:
                # Never left in progress: the initiative runner re-claims a step stuck that
                # way after an hour and would run it a second time through Alex.
                log.error(f"[{dept['name']}] work failed: {e}")
                from app.repositories.department_signal_repository import (
                    DepartmentSignalRepository as _Signals)
                from app.repositories.initiative_repository import InitiativeRepository
                InitiativeRepository().set_step_status(
                    step["id"], company_id, "blocked",
                    f"The work could not be run: {str(e)[:200]}. It can be run again.")
                _Signals().set_outcome(row["id"], company_id, "failed", str(e)[:500])
        return decision["decision"]

    @staticmethod
    def _ask_alex(company_id: str, dept: dict, found: list[dict], decision: dict,
                  now: datetime) -> None:
        from app.repositories.department_signal_repository import DepartmentSignalRepository

        by_id = {f["id"]: f for f in found}
        try:
            # Recorded last, so it is the department's latest row: when Alex answers it,
            # its recheck date becomes now and the director wakes with the answer.
            # "beside" - part of the same wake, not a wake of its own.
            DepartmentSignalRepository().record({
                "company_id": company_id, "department": dept["name"], "kind": STALE_PIPELINE,
                "subject_ids": [f["id"] for f in found],
                "payload": {"found": [by_id[a["id"]] for a in decision["ask"]], "beside": True},
                "decision": "escalate", "reason": ask_text(decision, found),
                "acted_on": [a["id"] for a in decision["ask"]],
                "recheck_after": (now + timedelta(days=decision["recheck_in_days"])).isoformat()})
        except Exception as e:
            log.warning(f"[{dept['name']}] request to Alex not recorded: {e}")

    @staticmethod
    def _director(dept: dict, charter: Charter) -> dict | None:
        from app.repositories.agent_repository import AgentRepository

        nodes = AgentRepository().get_by_department(dept["id"]) or []
        return (next((n for n in nodes if n.get("node_type") == "director"), None)
                or next((n for n in nodes if (n.get("role") or "") == charter.director_role), None))

    # ── the director's judgement ─────────────────────────────────────────────

    def _decide(self, company: dict, dept: dict, charter: Charter, director: dict,
                found: list[dict], active: list[dict], after_days: float,
                max_leads: int, new_left: int, *, recent: list[dict] | None = None,
                answer: dict | None = None) -> dict:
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
            f"open leads with no activity for {after_days:g} days or more. Decide, for EACH lead, "
            "what your department does about it:\n"
            "- act: it is Sales' move now, and within what Sales may do alone.\n"
            "- wait: not now - they told us when to come back, the last attempt was turned "
            "down and there is nothing new to say, or it is not worth the team's time. Say "
            "why. Silence is not a turn-down: most people do not answer a first email, and "
            "the follow-up after a quiet stretch is the work itself, not a repetition - it "
            "does not need new information, only a reason to answer now.\n"
            "- ask_alex: what they are waiting on needs a decision above Sales - money, a "
            "discount, a promise about the product, another department. Say exactly what has "
            "to be decided. Nothing is drafted for these until it is.\n"
            f"At most {max_leads} leads can be acted on. For the leads you act on, say whether "
            "they belong in work already running (home: existing, with its initiative_id) or "
            "deserve new work (home: new, with a name and what done looks like). "
            + ("Your department has already started as much new work this week as it may, so "
               "new work will not be followed. "
               if new_left <= 0 else "")
            + "A follow-up the founder turned down tells you something: do not send the same "
            "thing again. What your earlier moves led to is below - weigh it before repeating "
            "one. If Alex has answered something you raised, that answer stands; act on it. "
            "Send Sales lead messages directly only when this workspace's Sales delivery "
            "policy is enabled; otherwise request approval. Publishing and spending retain "
            "their separate approval gates. Say in how many days you want to look "
            "again if nothing new appears. Judge only from the facts below; a fact that is "
            "not there is unknown.\n"
            'Return ONLY JSON: {"leads": [{"id": "...", "action": "act|wait|ask_alex", '
            '"why": "..."}], "home": "existing|new", "initiative_id": "...", "name": "...", '
            '"outcome": "...", "question_for_alex": "...", "reason": "one line overall", '
            '"recheck_in_days": 3}'
        )
        context = {"quiet_leads": found, "work_already_running": running,
                   "what_your_earlier_moves_led_to": [
                       {"summary": r["summary"], "leads": r["leads"]} for r in (recent or [])]}
        if answer:
            context["alex_answered_what_you_raised"] = {
                "you_raised": answer.get("reason"), "on": str(answer.get("created_at"))[:10],
                "alex_said": answer.get("outcome_note")}
        user = json.dumps(context, ensure_ascii=False, default=str)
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
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        from app.repositories.initiative_repository import InitiativeRepository

        company_id = company["id"]
        by_id = {f["id"]: f for f in found}
        chosen = decision["acted_on"]
        why_now = (f"{director.get('name')}, your director, decided this needs doing: "
                   f"{decision['reason']}")
        alex = decision.get("alex_said")
        if alex:
            why_now += (f"\n\nSales asked Alex: {alex['asked']}\nALEX DECIDED: {alex['answer']}\n"
                        "For " + ", ".join(by_id[i]["company"] or i for i in chosen if i in alex["about"])
                        + ", write within that decision - it is what the company has agreed to.")
        play = self._play(company, dept, charter, found, chosen, why_now, self.FOLLOW_UP)
        status, why = play["status"], play["why"]
        InitiativeRepository().set_step_status(step["id"], company_id, status, why)
        DepartmentSignalRepository().set_outcome(signal["id"], company_id, status,
                                                 (why + "\n\n" if why else "")
                                                 + play["output"][:1000])
        self._tell(company, dept, director, decision, found, step, play["output"],
                   play["failed"], play["approvals"], missing=play["missing"],
                   makers=play["makers"], to_check=play["to_check"])
        return status

    #: What the writer is asked for. The leads, the research and how an email is queued are
    #: the same for every play; what the email is for is not.
    FOLLOW_UP = ("write a short follow-up that picks up where things stopped - from the "
                 "pipeline notes and the research only; nothing they do not say, and nothing "
                 "that goes against what the lead told us.")
    FIRST_EMAIL = ("write a short first email - we have never written to them. Why you are "
                   "writing to THEM, from the research only; the one thing we do that fits "
                   "it, from what you have about us only; one small, clear ask. Nothing about "
                   "them the research does not say.")

    def _play(self, company: dict, dept: dict, charter: Charter, found: list[dict],
              chosen: list[str], why_now: str, ask: str, *,
              email: str = "follow-up") -> dict:
        """Research each lead, write to each, and say honestly which got an email.

        Returns {status, why, output, failed, approvals, missing, makers, to_check}. Shared by
        every play that ends in an email per lead - following up a stalled one, approaching
        a new one - so the order, the per-lead retry and the coverage check are one piece
        of code and not a copy that drifts.
        """
        from app.repositories.agent_repository import AgentRepository
        from app.services.company.initiative_runner import InitiativeRunner

        company_id = company["id"]
        started = datetime.now(timezone.utc)
        team = {n.get("role"): n for n in AgentRepository().get_by_department(dept["id"]) or []}
        researcher, writer = team.get(charter.research_role), team.get(charter.outreach_role)
        by_id = {f["id"]: f for f in found}
        reachable = [i for i in chosen if by_id[i]["email"]]
        no_address = [by_id[i]["company"] or i for i in chosen if not by_id[i]["email"]]
        sender = self._sender(company)
        direct = ((company.get("guardrails") or {}).get("sales_delivery") or {}).get("enabled") is True
        delivery_note = ("Sales direct delivery is enabled. Send each final email now; no "
                         "approval is required. Report actual delivery per lead." if direct else
                         "Each email waits for the founder's approval; nothing is sent. "
                         "Report per lead what you queued.")

        def evidence():
            rows = InitiativeRunner._approvals_since(company_id, started)
            if direct:
                from app.services.outreach.sales_delivery_service import delivery_receipts
                rows += delivery_receipts(company_id, since=started - timedelta(seconds=15))
            return rows

        outputs, makers, failed = [], [], False
        research = ""
        if researcher:
            research = self._research(company, dept, researcher, [by_id[i] for i in chosen])
            outputs.append(f"## From {researcher.get('name')} "
                           f"({(researcher.get('role') or '').replace('_', ' ')})\n\n{research}")
            makers.append(researcher.get("name"))

        approvals: list[dict] = []
        refused: dict[str, dict] = {}            # lead_id -> the last refusal of its draft
        if not writer:
            failed = True
            outputs.append(f"Nobody in {dept['name']} writes outreach ({charter.outreach_role}).")
        elif reachable and direct and email in ("first email", "follow-up"):
            # Direct standing work composes a bounded message and calls its real
            # delivery tool. Its purpose comes from the director's actual brief.
            from app.agents.registry import agent_for
            agent = agent_for(company_id, {k: v for k, v in writer.items() if k != "department"})
            deliver = agent.deliver_first_contact if email == "first email" else agent.deliver_followup
            purpose = "\n\n".join(part for part in (why_now, ask) if part)
            for position, lead_id in enumerate(reachable):
                if position and datetime.now(timezone.utc) - started > PLAY_BUDGET:
                    break
                try:
                    result = deliver(by_id[lead_id], company, research, sender, purpose=purpose)
                    outputs.append(f"{by_id[lead_id]['company']}: {json.dumps(result, default=str)}")
                except Exception as exc:
                    outputs.append(f"{by_id[lead_id]['company']}: delivery work failed: {str(exc)[:300]}")
            makers.append(writer.get("name"))
        elif reachable:
            # First pass: every lead at once. Then each lead still without a follow-up gets
            # a pass of its own - a lead skipped in a list of four was skipped again in a
            # list of two, but a writer handed one lead has nothing else to do.
            batches, first = [list(reachable)], True
            while batches:
                # A slow provider must cost this play its remaining leads, not the tick.
                # Measured once: one lead took seventeen minutes, every call running to
                # its ninety-second limit. What is left is reported as not covered and is
                # found again the next time the pipeline is looked at.
                if not first and datetime.now(timezone.utc) - started > PLAY_BUDGET:
                    log.warning(f"[{dept['name']}] play over its time budget - "
                                f"{len(batches)} lead(s) left for next time")
                    break
                todo = batches.pop(0)
                why_refused = "".join(refusal_note(by_id[i], refused[i])
                                      for i in todo if i in refused)
                written, notes = self._specialist(company, dept, charter, writer, (
                    f"{why_now}\n\nTHE LEADS, exactly as the pipeline has them:\n"
                    f"{brief_for(found, todo)}"
                    + (f"\n\nWHAT RESEARCH FOUND:\n{research}" if research else "")
                      + "\n\nPROSPECT research describes THEIR product, not ours. Never turn "
                      "their enrichment, CRM or integration features into sender capabilities. "
                      "Use only the sender's documented product facts below. A first email "
                      "can ask whether our documented Sales or Marketing work is relevant; "
                      "it must not promise a custom workflow or integration.\n"
                      + str(company.get("description") or "")[:1800]
                    + f"\n\nThere are {len(todo)} lead(s) above. For EACH one, {ask} "
                    "It goes from the founder's own mailbox, "
                    f"so it is signed {sender}. Mention no link, file, attachment or document "
                    "you do not actually have - offer to send it instead. Queue each with its "
                    "own "
                    "send_outreach_email call, passing that lead's lead_id, to, subject and "
                    f"body. That is {len(todo)} send_outreach_email call(s). {delivery_note}"
                    + (f"\n\nLAST TIME THESE WERE NOT QUEUED, AND WHY:{why_refused}"
                       if why_refused else "")))
                for note in notes:
                    if note.get("lead_id") in by_id:
                        refused[note["lead_id"]] = note
                if written is None:
                    if first:
                        failed = True
                        break
                    continue            # that lead stays uncovered and is reported as such
                outputs.append(f"## From {writer.get('name')} "
                               f"({(writer.get('role') or '').replace('_', ' ')})"
                               + ("" if first else f" - again for {by_id[todo[0]]['company'] or todo[0]}")
                               + f"\n\n{written}")
                if writer.get("name") not in makers:
                    makers.append(writer.get("name"))
                if first:
                    first = False
                    approvals = evidence()
                    left = uncovered(reachable, approvals)
                    if left:
                        log.info(f"[{dept['name']}] {len(left)} lead(s) still without a "
                                 f"{email} - one pass for each")
                    batches = [[i] for i in left]

        output = "\n\n".join(outputs).strip()
        approvals = evidence()
        missing = uncovered(reachable, approvals)
        # Queued, but saying something about our product that nothing on file supports.
        # The founder is told which sentence, so the approval is a real check.
        to_check = [(by_id[i]["company"] or i, refused[i]["what"]) for i in reachable
                    if i not in missing and (refused.get(i) or {}).get("kind") == "flagged"]
        if failed:
            status, why = "blocked", ("The team's run broke before it produced the work - "
                                      "it can be run again.")
        elif missing or no_address:
            # Done is a fact about the leads, not about the run finishing: a follow-up
            # waiting for the founder for every lead acted on.
            status = "blocked"
            parts = []
            if missing:
                parts.append(f"no {email} is waiting for {len(missing)} of {len(reachable)}: "
                             + ", ".join(by_id[m]["company"] or m for m in missing))
            if no_address:
                parts.append("no email on file for " + ", ".join(no_address))
            why = "; ".join(parts)
            why = why[0].upper() + why[1:]
        else:
            status, why = "done", None
        return {"status": status, "why": why, "output": output, "failed": failed,
                "approvals": approvals, "makers": makers, "to_check": to_check,
                "missing": [by_id[m]["company"] or m for m in missing] + no_address,
                "queued": [i for i in reachable if i not in missing]}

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
                    task: str) -> tuple[str | None, list[dict]]:
        """One teammate's run, unattended: (their output or None when the run broke,
        the drafts their tools refused)."""
        from app.agents.job_file import JobFile
        from app.agents.registry import agent_for

        agent = agent_for(company["id"], {k: v for k, v in node.items() if k != "department"})
        # Unattended: department tools remain scoped; Sales delivery follows company policy.
        agent._restricted = True
        agent._drafts_allowed = True
        agent._human_departments = [str(dept["id"])]
        agent._job = JobFile.open(task, requested_by=(
            f"the {dept['name']} director's own decision - nobody asked"))
        try:
            result = agent.run(task, context=charter.text())
        except Exception as e:
            log.warning(f"[{dept['name']}] {node.get('role')} run failed: {e}")
            return None, list(getattr(agent, "_refused_drafts", None) or [])
        out = (result.get("output") or "").strip()
        refused = list(getattr(agent, "_refused_drafts", None) or [])
        return (None if result.get("failed") or not out else out), refused

    @staticmethod
    def _tell(company: dict, dept: dict, director: dict, decision: dict, found: list[dict],
              step: dict, output: str, failed: bool, approvals: list[dict],
              missing: list[str] | None = None, makers: list[str] | None = None,
              to_check: list[tuple[str, list[str]]] | None = None) -> None:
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
            lines += ["", "*Sales email status*"]
            lines += [f"- {(a.get('payload') or {}).get('to')}: {follow_up_state(a)}"
                      for a in approvals[:10]]
        elif not failed:
            lines += ["", "Nothing is waiting for your approval from this."]
        if to_check:
            lines += ["", "*Check before you approve* - these say something about our product "
                          "that nothing on file supports:"]
            lines += [f"- {name}: " + "; ".join(f'"{w}"' for w in what)
                      for name, what in to_check]
        if missing and not failed:
            lines += ["", f"*No follow-up prepared for:* {', '.join(missing)}. {who} will look "
                          "at these again when the pipeline is next checked."]
        by_id = {f["id"]: f for f in found}
        if decision.get("ask"):
            lines += ["", "*Taken to Alex* - nothing drafted until it is decided:"]
            lines += [f"- {(by_id.get(a['id']) or {}).get('company') or a['id']}: {a['why']}"
                      for a in decision["ask"]]
        waits = [w for w in decision.get("wait") or [] if w.get("why")]
        if waits:
            lines += ["", "*Left for now:*"]
            lines += [f"- {(by_id.get(w['id']) or {}).get('company') or w['id']}: {w['why']}"
                      for w in waits[:10]]
        short = "\n".join(lines)
        full = short + (f"\n\n{output}" if output and not failed else "")
        deliver(company["id"], company, short, header="",
                subject=titled(company, f"{dept['name']}: {step.get('title')}"),
                kind="initiative", subject_id=str(step.get("initiative_id")),
                chat_title=step.get("initiative_name"), broadcast=False, chat_body=full)
