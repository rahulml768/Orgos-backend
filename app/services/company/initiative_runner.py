"""An initiative's steps run themselves, each on its day.

Until this existed an initiative was a list Alex kept. The founder said "we launch next
week", the plan was recorded with its dates, and then nothing moved unless they came back
and asked for each piece - between turns nothing happens at all. The plan knew the launch
was on the 12th; nobody acted on knowing it. A plan that waits to be asked is a reminder,
and the founder already had the reminder.

So a step that belongs to a TEAM is handed to that team when its day comes, exactly as Alex
would hand it over in chat, and the founder is told what came back - in the conversation
where they asked, so "change the headline" lands where the context already is.

WHAT IT MAY DO: PREPARE. Nobody is watching this run, so it is restricted (see
EmployeeAgent._apply_restriction) with drafting allowed: teammates research, write, design
and raise approvals. Nothing is published, sent or spent here - the approval is where that
happens, and it waits for the founder as it always does.

WHAT DECIDES WHEN: THE PLAN. A step runs on the date the plan gave it (or as soon as it can,
if it has none), once everything it waits on is done. The dates the founder was shown are
the dates things happen - there is no second schedule to disagree with the first.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import date, datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: A step left in_progress this long was being run by something that died (a deploy, a
#: crash). Four times the longest a real run takes, so a slow one is never run twice.
STALE_AFTER_MINUTES = 60

#: Background ticks do one step per company: each is a department's worth of work, and
#: the next tick is thirty minutes away. The run started the moment a plan is made does
#: today's steps in one go (see `start_now`), bounded by this.
MAX_STEPS_AT_KICKOFF = 3

#: What Alex holds in this run: the hand-off, and enough reading to brief it properly.
#: Passing an override is also what marks the run restricted, and that travels.
STEP_TOOLS = frozenset({
    "delegate_to_department", "delegate_to_specialist",
    "search_memory", "find_deliverable", "get_brand_strategy",
})

# mission.record writes this owner on the first line. Match the whole line so a
# quoted draft or an incidental employee name cannot reroute an unrelated step.
_MISSION_OWNER = re.compile(
    r"^This part of the week is (?P<name>[^\n()]+)['\u2019]s "
    r"\((?P<role>[^\n()]+)\) [-\u2013\u2014] hand it to them\.$", re.IGNORECASE)

STEP_BRIEF = """[A STEP OF THE PLAN IS DUE - nobody asked just now; the founder asked when the plan was made]
You are Alex. The founder set an outcome with a date, the plan below was agreed, and today
one step of it belongs to one of your teams. Get that step done by them, now.

Hand it to the team named as its owner with ONE delegate_to_department call. Brief them the
way you would in chat: what has to exist when they finish, what it is for, the date it
serves, and what the steps before it already produced. Use what the company profile and
memory hold; do not ask the founder anything first.

This run prepares. The team may research, write, design and raise an approval for anything
that would publish, send or spend - they cannot do those things themselves here, and
neither can you. If the step is itself a publish or a send, what "done" means today is
that it is ready and its approval is waiting for the founder.

Nobody reads this work before the founder does, so say in the brief what you would catch
if you were watching: nothing in it may be invented. A person, a contact detail, a
customer, a price or a figure that did not come from something the team actually read is
left out, or written down as still to be found - never filled in to make the work look
complete. A short list of real things is worth more than a full one nobody can trust.

What the team hands back has to BE the work, not a note that it exists: the copy written
out, the list itself, the document - in their reply, or in a file or an approval that holds
it. Tell them so. "The assets are complete and attached" with nothing attached is a step
nobody can use.

Put the step's "Done when" in your brief word for word, and say that the work is checked
against it part by part: every platform, file and item it names, in the form it names - a
different document in its place is not it, and a part they cannot make is said by name.

Then reply with ONLY a JSON object:
{"status": "done" | "blocked", "summary": "one or two sentences: what now exists",
 "needs_founder": "what only they can do next, or empty"}
"blocked" is for a step that genuinely could not be done - a tool that is not connected,
something only the founder knows. Say exactly what is missing in "summary".
"""


DELIVERED = ("the_work", "part", "only_a_claim", "stopped_short", "could_not")


def owner_depth(role: str) -> int:
    """How deep in the delegation tree a mission part's owner runs.

    A leaf, so one task cannot grow into a department-wide plan - except a team lead, who
    runs one level above the leaves so it can delegate to its own people and no further."""
    from app.agents.base import MAX_DELEGATION_DEPTH
    from app.services.departments.mission import LEAD_ROLES
    return MAX_DELEGATION_DEPTH - 1 if role in LEAD_ROLES else MAX_DELEGATION_DEPTH


def done_when(brief: str) -> str:
    """The step's own acceptance line - "Done when: ..." - or "" when the brief has none."""
    m = re.search(r"(?im)^\s*done when\s*:\s*(.+?)\s*$", brief or "")
    return m.group(1).strip() if m else ""


def _done_when_rule(brief: str) -> str:
    """Said to whoever does a step: every part of its Done when, each named in the reply.

    Asked for "two teaser graphics - one for LinkedIn and one for X", the designer made four
    for LinkedIn and none for X; asked for "an SEO keyword brief for the homepage and the
    demo page", the team returned a general SEO report. Each was told the step, and neither
    was told that the step is checked against its Done when, part by part.
    """
    line = done_when(brief)
    if not line:
        return ""
    return ("THIS STEP IS CHECKED AGAINST ITS 'DONE WHEN', PART BY PART: " + line + "\n"
            "Deliver every part it names - each platform, each file, each item - and nothing "
            "else in its place: a different document is not the one asked for. What is checked "
            "is what the work holds, not its file format: a markdown page and an HTML report "
            "holding the same numbers are the same work. A part you cannot make is said by name, never dropped. End your reply "
            "with one line per part of the Done when, saying where it is in your work.\n\n")


def what_was_delivered(step: dict, team: dict, approvals: list[dict],
                       made: list[dict] | None = None) -> dict:
    """Can the founder open the work this step asked for? {"delivered", "missing"}.

    WHY THIS EXISTS. Measured on a real plan, with nobody watching: the step "Draft launch
    announcement copy" came back "The launch announcement copy is now complete and ready for
    founder review" - four hundred characters, no copy in them, no file, no approval - and
    was marked done. The step before it raised an approval saying "social posts, email copy
    and landing-page draft are attached" with one landing page attached. A step was done
    when its team wrote something back; saying the work exists was enough.

    The reading is a model's, asked as a named choice so that code can act on it:
        the_work      what was asked for is there to open - in the reply, a file, an approval
        part          some of it is there, some is only said to exist
        only_a_claim  the reply says it was made; the thing itself is nowhere
        stopped_short the team stopped, and what it says is still needed is work it can do
                      itself - research, reading what is public, a tool it has
        could_not     the team says it could not be done, and what it lacked is out of its
                      reach - an account, someone else's decision, a thing nobody can read
    could_not is its own answer because it is the honest one, and sending it back is how it
    stops being honest. Measured: asked to refine sixty-one drafts nobody on the team could
    read, three specialists each said so; the step was sent back for "the work itself", and
    the director returned five briefs written from nothing and it was marked done.
    stopped_short is split from it because "could not" was then answered for a team that
    had not tried. Asked to rank nine accounts by how likely each is to yield a contact,
    the researcher scored what was on file, the director wrote that the rest "still needs
    fresh external research", and the check called that could_not - the step stuck, and the
    founder was asked to do the research the researcher has a tool for.
    An unavailable check cannot certify delivery. Keep the returned work, block the step
    for review, and do not ask the team to produce the same artifacts again.
    """
    held = []
    for a in approvals or []:
        payload = a.get("payload") if isinstance(a.get("payload"), dict) else {}
        held.append({"type": a.get("type"), "title": a.get("title"),
                     "holds": json.dumps(payload, ensure_ascii=False, default=str)[:600]})
    files = [{"name": f.get("name"), "title": f.get("title"), "type": f.get("report_type")}
             for f in (team.get("files") or []) if isinstance(f, dict)]
    contents = []
    if step.get("company_id"):
        # Titles cannot show whether a market brief actually covers all the rivals.
        # The reader anchors each report in this company's own artifact directory.
        from app.services.analytics.research_deliverable_service import ResearchDeliverableService
        reader, seen, budget = ResearchDeliverableService(), set(), 12000
        for file in team.get("files") or []:
            report_id = str(file.get("report_id") or "") if isinstance(file, dict) else ""
            if not report_id or report_id in seen or budget <= 0 or len(contents) >= 4:
                continue
            seen.add(report_id)
            try:
                stored = reader.read(str(step["company_id"]), report_id)
            except Exception as exc:
                log.debug(f"delivery evidence unavailable for {report_id}: {exc}")
                stored = None
            if stored and str(stored.get("content") or "").strip():
                whole = str(stored["content"])
                excerpt = whole[:min(6000, budget)]
                # Said, not left to be guessed: a 30-minute demo script read to its 6,000th
                # character was judged "missing the rest of the script", and run again.
                contents.append({"report_id": report_id, "title": stored.get("title"), "content": excerpt,
                                 **({"cut_here_by_this_check": f"{len(whole)} characters in the file; "
                                     f"only the first {len(excerpt)} are shown"} if len(whole) > len(excerpt) else {})})
                budget -= len(excerpt)
    system = (
        "A team was given one step of a plan to do with nobody watching. Below are the step, "
        "what the team wrote back, the files it made, and what it left waiting for the "
        "founder's approval. Decide what the founder can actually OPEN AND READ of the work "
        "this step asked for.\n"
        "Use the step's brief, especially its 'Done when' condition, as the acceptance "
        "criteria - read for WHAT it asks for (the facts, figures, sections, items), never "
        "for the container. Its format words - markdown, HTML, PDF, one-page, a report, one "
        "file or two - are not parts of the work: 'a one-page markdown report of the latest "
        "figures' is met when those figures are there to read, in the reply or in files of "
        "any format. Never call work missing only because its format or its number of "
        "files differs from the one named. Do not invent extra prerequisites or change the assigned outcome: "
        "a qualification list is not a contact-finding task, and a report about missing "
        "data need not obtain that data unless its brief asks it to.\n"
        "When readable file contents are supplied, check the required parts against "
        "those contents. A file's title alone does not prove every requested part is there.\n"
        "- the_work: what the step asked for is itself there - written out in the reply, or "
        "held by a file or an approval listed below.\n"
        "- part: some of it is there; the rest is only said to exist.\n"
        "- only_a_claim: the reply says the work was made, attached or completed, but the "
        "work itself is not in the reply and nothing listed holds it.\n"
        "- stopped_short: the team stopped before the work was done, and what it says is "
        "still needed is something it can get or do itself - researching, reading what "
        "is public, running a tool it has, working through the rest of a list. Name "
        "what it said is still needed.\n"
        "- could_not: the reply says the work could NOT be done, and what was lacking is "
        "out of the team's reach - an account nobody connected, a decision that is "
        "somebody else's, something nobody on the team can read or reach, something "
        "only somebody else knows. Name what was lacking.\n"
        "Anything marked cut_here_by_this_check - a file's contents, or what the team wrote - "
        "was shortened for you: what follows the cut is there, so judge the part shown and "
        "never call the rest missing.\n"
        "made_while_this_step_ran lists the documents and images the company's workspace "
        "gained while the team worked. They are the team's work when they are what the step "
        "asked for - a picture the step asked for is delivered by an image made then, a "
        "report by a document made then - and nothing when they are about something else. "
        "The form a file takes - a table, a page, a sheet instead of a document - "
        "is not missing work when its contents are what the step asked for.\n"
        "Posts for publishing that the step wants ready for the founder's review or approval "
        "are there only when an approval below holds them: posts are approved and published "
        "from Approvals, and a table or file of their copy cannot be - name them missing as "
        "'the posts in Approvals'.\n"
        "A sentence saying a thing was written is not the thing. A file or an approval "
        "counts only for what its own title and contents show it holds - one that says "
        "something is attached holds nothing. For part and only_a_claim, name what is "
        "missing, in the step's own words.\n"
        "First list asked_for: each fact, figure, section or item the Done when asks to "
        "exist, in content words only - drop every format word (markdown, HTML, PDF, "
        "one-page, report, file). For each, say where it can be read: quote the words from "
        "the_team_wrote or readable_file_contents that hold it, or 'nowhere'. Then judge "
        "delivered against asked_for alone, and name in missing only entries found nowhere.\n"
        'Return ONLY JSON: {"asked_for": [{"item": "...", "found": "quoted words, or nowhere"}], '
        '"delivered": "the_work|part|only_a_claim|stopped_short|could_not", '
        '"missing": ["..."]}'
    )
    wrote = str(team.get("sections") or "")
    user = json.dumps({
        "plan": step.get("initiative_name"), "step": step.get("title"),
        "brief": str(step.get("brief") or "")[:8000],
        "the_team_wrote": wrote[:9000],
        # Said, not left to be guessed: cut silently at 9,000, a demo script came back
        # "missing the rest of the script" and five documents in one reply were "not there".
        **({"the_team_wrote_cut_here_by_this_check":
            f"{len(wrote)} characters written; only the first 9000 are shown"}
           if len(wrote) > 9000 else {}),
        "files_it_made": files, "waiting_for_approval": held,
        "readable_file_contents": contents,
        # What the workspace gained while the team worked. Only the files the director's
        # hand-off listed were seen: four images made for "two teaser graphics" and an SEO
        # report made for "an SEO audit" were judged not there, and both steps blocked.
        "made_while_this_step_ran": (made or [])[:12],
    }, ensure_ascii=False, default=str)
    try:
        from app.services.outreach.public_contacts import _ask
        raw = _ask(system, user)
    except Exception as e:
        log.warning(f"delivery check skipped for '{step.get('title')}': {e}")
        raw = None
    raw = raw if isinstance(raw, dict) else {}
    said = str(raw.get("delivered") or "").strip().lower()
    if said not in DELIVERED:
        return {"delivered": "unverified", "missing": [], "unchecked": True}
    missing_raw = raw.get("missing")
    if isinstance(missing_raw, str):
        missing_raw = [missing_raw]
    elif missing_raw is not None and not isinstance(missing_raw, list):
        return {"delivered": "unverified", "missing": [], "unchecked": True}
    missing = [" ".join(str(m).split())[:160] for m in (missing_raw or []) if str(m).strip()]
    return {"delivered": said, "missing": missing[:6]}


def stopped_on(error: Exception) -> str:
    """Why a step stopped on an error, said to the founder. The error's own text was the whole reason
    before - one plan's step read "Invalid IPv6 URL" - and it told them nothing, not even that it was
    ours to fix."""
    detail = " ".join(str(error).split())[:160]
    return ("It stopped on an error on our side, not on anything you need to do or send; it can be run "
            f"again once that is fixed. ({type(error).__name__}{': ' + detail if detail else ''})")


def due_steps(steps: list[dict], team_names: list[str], today: date,
              *, stale_before: datetime | None = None,
              department: str | None = None) -> list[dict]:
    """The steps to work on now, in the order to do them. Pure: no clock, no database.

    A step is due when it is a team's (its owner names an installed team), it has not been
    started (or was started by a run that died), everything it waits on is done, and its
    day has come - a step with no date of its own is due as soon as it is unblocked.
    """
    teams = {t.strip().lower(): t for t in team_names if (t or "").strip()}
    scope = department.strip().lower() if isinstance(department, str) else None
    if department is not None and (scope is None or scope not in teams):
        return []
    done = {s["id"] for s in steps if s.get("status") == "done"}
    known = {s["id"] for s in steps}
    out = []
    for step in steps:
        team = owning_team(step.get("owner"), teams)
        if not team:
            continue
        if scope is not None and scoped_owning_team(step.get("owner"), teams) != teams[scope]:
            continue
        status = step.get("status")
        if status == "in_progress":
            if not (stale_before and _moment(step.get("updated_at")) < stale_before):
                continue
        elif status != "pending":
            continue
        # A dependency that is no longer among the live steps belonged to an initiative
        # that has since closed. It cannot be waited on, so it does not hold this one up.
        if any(d in known and d not in done for d in (step.get("depends_on") or [])):
            continue
        due = _day(step.get("due_date"))
        if due and due > today:
            continue
        out.append({**step, "team": team})
    out.sort(key=lambda s: (_day(s.get("due_date")) or today, s.get("position") or 0))
    return out


def owning_team(owner: str | None, teams: dict[str, str]) -> str | None:
    """The installed team an owner names, or None when it is the founder's or nobody's."""
    text = (owner or "").strip().lower()
    if not text:
        return None
    if text in teams:
        return teams[text]
    # "Marketing team" and "the Sales department" still mean the team.
    for key, name in teams.items():
        if text.startswith(key + " ") or text.endswith(" " + key) or f" {key} " in f" {text} ":
            return name
    return None


def scoped_owning_team(owner: str | None, teams: dict[str, str]) -> str | None:
    """Resolve one installed team; shared or unknown owners cannot enter a scoped run."""
    text = str(owner or "").strip().lower()
    if text in teams:
        return teams[text]
    matches = [name for key, name in teams.items()
               if text.startswith(key + " ") or text.endswith(" " + key)
               or f" {key} " in f" {text} "]
    return matches[0] if len(matches) == 1 else None


def _day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _moment(value) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return datetime.min.replace(tzinfo=timezone.utc)


def what_runs(company_id: str, initiative_id: str) -> dict:
    """For one plan: how many steps a team owns, and which of them start today.

    Asked by the turn that records the plan, so its reply says exactly what the runner is
    about to do - the same `due_steps` decides both. {"team_steps": int, "today": [titles]}
    """
    from app.repositories.department_repository import DepartmentRepository
    from app.repositories.initiative_repository import InitiativeRepository
    from app.services.company.company_clock import local_now

    steps = [s for s in InitiativeRepository().all_active_steps(company_id)
             if str(s.get("initiative_id")) == str(initiative_id)]
    names = [d.get("name") or "" for d in DepartmentRepository().get_by_company(company_id) or []
             if d.get("status", "active") == "active" and not d.get("is_temporary")]
    teams = {t.strip().lower(): t for t in names if t.strip()}
    return {
        "team_steps": sum(1 for s in steps if owning_team(s.get("owner"), teams)),
        "today": [str(s.get("title")) for s in due_steps(steps, names, local_now(company_id).date())],
    }


class InitiativeRunner:

    def run_for_all_companies(self) -> dict:
        from app.repositories.company_repository import CompanyRepository
        counts = {"done": 0, "blocked": 0, "failed": 0}
        for company in CompanyRepository().get_all():
            try:
                result = self.run_for_company(company["id"], company=company)
                for key in counts:
                    counts[key] += int(result.get(key, 0))
            except Exception as exc:
                counts["failed"] += 1
                log.warning(f"initiative runner failed for {company.get('id')}: {exc}")
        return counts

    def run_for_company(self, company_id: str, *, company: dict | None = None,
                        limit: int = 1, department: str | None = None,
                        initiative_id: str | None = None) -> dict:
        """Run due work and recover reports, optionally for one department or plan."""
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.department_repository import DepartmentRepository
        from app.repositories.initiative_repository import InitiativeRepository
        from app.services.company.company_clock import local_now
        from app.services.company.guardrail_service import GuardrailService

        counts = {"done": 0, "blocked": 0, "failed": 0}
        repo = InitiativeRepository()
        # The same switch that turns the rest of the background work off. A settings read
        # that fails must not quietly turn this on.
        if not GuardrailService().get_guardrails(company_id).get("monitoring_enabled", True):
            return {**counts, "skipped": True}
        company = company or CompanyRepository().get_by_id(company_id)
        if not company:
            return {**counts, "skipped": True}

        initiative_scope = str(initiative_id).strip() if initiative_id is not None else None
        if initiative_scope == "":
            return counts
        scope = department.strip().lower() if isinstance(department, str) else None
        if department is not None and not scope:
            return counts
        teams = None
        if scope is not None:
            # Ownership is checked before a recovery attempt can change a receipt.
            # A paused, temporary, shared, or different team is outside this worker.
            teams = [d.get("name") or "" for d in DepartmentRepository().get_by_company(company_id) or []
                     if d.get("status", "active") == "active" and not d.get("is_temporary")]
            installed = {name.strip().lower(): name for name in teams if name.strip()}
            if scope not in installed:
                return counts

        # Recover returned work and reports before spending another team run. A receipt
        # survives both a failed status write and a crash between that write and delivery.
        from app.services.company import initiative_step_receipts as receipts
        waiting = receipts.pending(company_id)
        if initiative_scope is not None:
            # A new plan's kickoff must not resume unrelated work or notifications.
            # Older receipts can identify their plan only in the saved step.
            waiting = [receipt for receipt in waiting if str(
                receipt.get("initiative_id") or
                ((receipt.get("payload") or {}).get("step") or {}).get("initiative_id") or ""
            ) == initiative_scope]
        if scope is not None:
            # A department worker must not recover another team's reports or consume
            # its recovery quota. Older receipts identify the team only in the step.
            def belongs_to_scope(receipt):
                saved_step = ((receipt.get("payload") or {}).get("step") or {})
                explicit = str(receipt.get("department") or "").strip().lower()
                owner = saved_step.get("owner")
                if explicit:
                    return (explicit == scope and
                            (not owner or scoped_owning_team(owner, installed) == installed[scope]))
                return scoped_owning_team(owner, installed) == installed[scope]
            waiting = [receipt for receipt in waiting if belongs_to_scope(receipt)]
        for receipt in waiting[:max(1, limit)]:
            try:
                receipt = receipts.note_attempt(receipt, company_id)
                outcome = self._finish_receipt(company, receipt)
            except Exception as exc:
                log.warning(f"initiative result recovery failed: {exc}")
                outcome = "failed"
            counts[outcome] = counts.get(outcome, 0) + 1
        # Reporting has its own small recovery quota and uses no employee/model run.
        # A broken chat store must not starve another department's due work.
        remaining = max(1, limit)
        steps = repo.all_active_steps(company_id)
        if not steps:
            return counts

        if teams is None:
            teams = [d.get("name") or "" for d in DepartmentRepository().get_by_company(company_id) or []
                     if d.get("status", "active") == "active" and not d.get("is_temporary")]
        stale = datetime.now(timezone.utc) - timedelta(minutes=STALE_AFTER_MINUTES)
        todo = due_steps(steps, teams, local_now(company_id, company=company).date(),
                         stale_before=stale, department=department)
        if initiative_scope is not None:
            # Filter after resolving dependencies against every active step: a plan
            # can still wait on work filed under another initiative.
            todo = [step for step in todo if str(step.get("initiative_id") or "") == initiative_scope]
        if scope is not None:
            # Resolve against every installed team before filtering, so a distinct
            # department called "Marketing Operations" is not mistaken for Marketing.
            # All steps also remain available for cross-department dependencies.
            todo = [step for step in todo if step["team"].strip().lower() == scope]
        waiting_ids = {(r.get("payload") or {}).get("step", {}).get("id") for r in waiting}
        todo = [step for step in todo if step["id"] not in waiting_ids]
        for step in todo[:remaining]:
            claim = repo.claim_step(step["id"], company_id, stale_before=stale.isoformat())
            if not claim:
                continue          # someone else has it
            step = {**step, "claim_updated_at": claim["updated_at"]}
            try:
                outcome = self._work(company, step, steps)
            except Exception as exc:
                log.exception(f"initiative step {step['id']} failed: {exc}")
                outcome = "failed"
            counts[outcome] = counts.get(outcome, 0) + 1
        return counts

    def start_now(self, company_id: str, *, initiative_id: str | None = None) -> None:
        """Do today's steps without waiting for the next tick, off the caller's thread.

        Called when a plan is made: the founder has just been told the first step starts
        today, and "today" should not mean "within half an hour, when the clock comes
        round". A daemon thread, so a restart is never held up by it - a step it leaves
        half-done is picked up again by the stale claim.
        """
        def _go():
            try:
                self.run_for_company(company_id, limit=MAX_STEPS_AT_KICKOFF,
                                     initiative_id=initiative_id)
            except Exception as e:
                log.warning(f"initiative kickoff run failed for {company_id}: {e}")

        threading.Thread(target=_go, name="initiative-kickoff", daemon=True).start()

    # ── one step ─────────────────────────────────────────────────────────────

    def _work(self, company: dict, step: dict, all_steps: list[dict]) -> str:
        from app.repositories.initiative_repository import InitiativeRepository
        repo = InitiativeRepository()
        company_id = company["id"]
        started = datetime.now(timezone.utc)
        log.info(f"initiative step starting: '{step.get('title')}' "
                 f"({step.get('initiative_name')}) -> {step['team']}")
        result = None
        try:
            result = self._run_team(company, step, all_steps)
            result = self._made_good(company, step, all_steps, result, started)
        except Exception as e:
            log.warning(f"initiative step run failed: {type(e).__name__}: {e}")
            # Blocked, with the reason, rather than back to pending: a step that fails
            # the same way every thirty minutes would spend a department's work each
            # time and say nothing. Blocked is visible in every review until someone
            # looks at it.
            why = stopped_on(e)
            if step.get("claim_updated_at"):
                result = {**(result if isinstance(result, dict) else {}),
                          "status": "blocked", "summary": why}
                return self._save_and_finish(company, step, result, all_steps, started,
                                             failed=True)
            saved = repo.set_step_status(step["id"], company_id, "blocked", why,
                                 **self._claim_filter(step))
            if not saved:
                return "failed"
            self._tell(company, step, {**(result if isinstance(result, dict) else {}),
                                      "status": "blocked", "summary": why}, [], all_steps)
            return "failed"

        if step.get("claim_updated_at"):
            return self._save_and_finish(company, step, result, all_steps, started)

        status = "done" if result["status"] == "done" else "blocked"
        saved = repo.set_step_status(step["id"], company_id, status,
                             result.get("summary") if status == "blocked" else None,
                             **self._claim_filter(step))
        if not saved:
            log.error(f"initiative step {step['id']} result not saved or claim superseded")
            return "failed"
        self._tell(company, step, result, self._approvals_since(company_id, started), all_steps)
        return status

    def _save_and_finish(self, company, step, result, all_steps, started, *, failed=False):
        from app.services.company import initiative_step_receipts as receipts
        try:
            receipt = receipts.save(company, step, result,
                                    self._approvals_since(company["id"], started), all_steps)
            outcome = self._finish_receipt(company, receipt)
            return "failed" if failed else outcome
        except Exception as exc:
            log.warning(f"initiative result retained for recovery if recorded: {exc}")
            return "failed"

    def _finish_receipt(self, company: dict, receipt: dict) -> str:
        from app.repositories.initiative_repository import InitiativeRepository
        from app.services.company import initiative_step_receipts as receipts
        payload = receipt["payload"]
        step, result = payload["step"], payload["result"]
        if receipt.get("outcome") in ("reported", "superseded"):
            return ("done" if result.get("status") == "done" else "blocked") if (
                receipt["outcome"] == "reported") else "superseded"
        repo = InitiativeRepository()
        current = repo.get_step(step["id"], company["id"])
        status = "done" if result.get("status") == "done" else "blocked"
        completed_at = receipt["created_at"]
        claim = step.get("claim_updated_at")
        own_completion = bool(current and current.get("status") == status
                              and _moment(current.get("updated_at")) == _moment(completed_at))
        if not own_completion:
            if not (current and current.get("status") == "in_progress"
                    and _moment(current.get("updated_at")) == _moment(claim)):
                receipts.amend(receipt, company["id"], status="superseded",
                               note="The step was changed or claimed by another worker.")
                return "superseded"
            saved = repo.set_step_status(step["id"], company["id"], status,
                        result.get("summary") if status == "blocked" else None,
                        claimed_at=claim, completed_at=completed_at)
            if not saved:
                return "failed"
        if receipt.get("outcome") != "committed":
            receipt = receipts.amend(receipt, company["id"], status="committed")
        delivery = self._tell(company, {**step, "report_id": receipt["id"]}, result,
                              payload.get("approvals") or [], payload.get("all_steps") or [])
        if not delivery or not (delivery.get("chat") or delivery.get("saved_to_probe")):
            return "failed"
        receipts.amend(receipt, company["id"], status="reported", delivery=delivery)
        return status

    @staticmethod
    def _claim_filter(step: dict) -> dict:
        return ({"claimed_at": step["claim_updated_at"]}
                if step.get("claim_updated_at") else {})

    def _made_good(self, company: dict, step: dict, all_steps: list[dict], result: dict,
                   started: datetime) -> dict:
        """Done is the work being there to open - not the team saying it is.

        One look at what came back. If the work is missing, the team gets the step once
        more, told exactly what the founder cannot open. If it is still missing, the step
        is stuck and says what is missing - which is true, and visible in every review -
        instead of done, which nobody would ever look at again.
        """
        if result.get("status") != "done":
            return result
        company_id = company["id"]
        team = result.get("team") or {}
        verdict = what_was_delivered(step, team, self._approvals_since(company_id, started),
                                     self._made_since(company_id, started))
        if verdict.get("unchecked"):
            return self._unverified(result)
        if verdict["delivered"] == "the_work":
            return result
        missing = "; ".join(verdict["missing"]) or "the work the step asked for"
        if verdict["delivered"] == "could_not":
            # Said plainly and not sent back: a team that cannot do a thing and says why
            # has given the right answer, and asking again for "the work" gets one made up.
            log.info(f"initiative step '{step.get('title')}': could not be done - {missing}")
            return {**result, "status": "blocked",
                    "summary": f"{step['team']} could not do this: {missing}.",
                    "needs_founder": result.get("needs_founder") or missing}
        log.info(f"initiative step '{step.get('title')}': reported done, but not there to "
                 f"open ({verdict['delivered']}: {missing}) - sent back once")
        if verdict["delivered"] == "stopped_short":
            correction = (
                "This step was run once already and the team stopped before finishing it. "
                f"It said this is still needed: {missing}. That is the team's own work - "
                "do it now, with the team's own tools, and put the result itself in the "
                "reply. What the first run did produce stays; only what is still needed is "
                "needed now. If, having tried, something turns out to be out of reach - an "
                "account, a decision, a thing nobody on the team can read - say exactly "
                "what, and stop: work made up to fill the gap is the wrong answer.")
        else:
            correction = (
                "This step was run once already and came back as finished, but the founder "
                f"cannot open the work: {missing}. Have the team put the work ITSELF in "
                "their reply - the copy written out, the list, the document, in full - or "
                "queue it for approval with its content. A sentence saying it exists is "
                "not the work. What the first run did produce stays; only what is missing "
                "is needed now. If it cannot be done because something is lacking - a thing "
                "nobody on the team can read or reach - say exactly what, and stop: that is "
                "the right answer, and work made up to fill the gap is the wrong one.")
        try:
            again = self._run_team(company, step, all_steps, correction=correction)
        except Exception as e:
            log.warning(f"initiative step retry failed: {e}")
            again = None
        if again:
            second = again.get("team") or {}
            team = {"makers": list(dict.fromkeys((team.get("makers") or []) + (second.get("makers") or []))),
                    "sections": "\n\n".join(x for x in (team.get("sections"), second.get("sections")) if x),
                    "files": (team.get("files") or []) + (second.get("files") or []),
                    # The step's Work item, which `_tell` settles. Dropped here, every step
                    # that was sent back left its owner "Working on: ..." for good - Noa's
                    # blocked tracking-plan step was still in_progress two days later.
                    "work_task_id": second.get("work_task_id") or team.get("work_task_id")}
            if again.get("status") == "blocked":
                # Trying the missing work can uncover a real external dependency. Keep
                # everything both runs produced and say what actually stopped this one.
                return {**again, "team": team, "status": "blocked",
                        "summary": again.get("summary") or
                                   f"{step['team']} could not finish: {missing}.",
                        "needs_founder": again.get("needs_founder") or
                                         result.get("needs_founder") or ""}
            verdict = what_was_delivered(step, team, self._approvals_since(company_id, started),
                                         self._made_since(company_id, started))
            if verdict.get("unchecked"):
                return self._unverified({**again, "team": team})
            if verdict["delivered"] == "the_work":
                return {**again, "team": team}
            missing = "; ".join(verdict["missing"]) or missing
        # Said as what happened. One summary for every kind read "the work is not there to open:
        # official logo file" for a mock-up whose designer had stopped for want of a logo - as if
        # the logo were the work.
        if verdict["delivered"] == "stopped_short":
            summary = (f"{step['team']} stopped before finishing this, twice. Still needed: {missing}.")
        elif verdict["delivered"] == "could_not":
            summary = f"{step['team']} could not finish this: {missing}."
        else:
            summary = (f"{step['team']} reported this finished, but the work is not there to "
                       f"open: {missing}. It was sent back once and is still missing.")
        return {**result, "team": team, "status": "blocked", "summary": summary,
                "needs_founder": result.get("needs_founder")
                                 or (missing if verdict["delivered"] == "could_not" else "")}

    @staticmethod
    def _unverified(result: dict) -> dict:
        return {**result, "status": "blocked",
                "summary": "The team returned work, but its delivery check was unavailable. "
                           "The work is preserved below; completion has not been verified.",
                "needs_founder": "Review the returned work before marking this step done."}

    def _run_team(self, company: dict, step: dict, all_steps: list[dict], *,
                  correction: str = "") -> dict:
        """Alex hands the step to its team. Returns {status, summary, needs_founder, team}."""
        first_line = str(step.get("brief") or "").strip().split("\n", 1)[0].strip()
        owner = _MISSION_OWNER.fullmatch(first_line)
        from app.services.departments.modules import RETIRED
        retired = bool(owner) and re.sub(r"[\s-]+", "_", owner.group("role").strip().casefold()) in RETIRED
        if owner and not retired:
            return self._run_named_owner(company, step, all_steps, owner.group("name"),
                                         owner.group("role"), correction=correction)
        # A week planned while the team still had leads names one of them; leads are no longer
        # installed, so the step goes to the department through Alex, and the director hands
        # it to the people who do it.
        if not retired and first_line.lower().startswith("this part of the week is "):
            raise RuntimeError("The mission's named owner could not be read; no employee was run.")

        from app.agents.ceo.agent import CeoAgent
        from app.services.company.promise_work import team_work

        siblings = [s for s in all_steps if s.get("initiative_id") == step.get("initiative_id")]
        plan = {
            "initiative": step.get("initiative_name"),
            "target_date": str(step.get("effective_due") or ""),
            "step_due_today": {"title": step.get("title"), "owner": step["team"],
                               "due_date": step.get("due_date"),
                               # What the team is handed beyond the title - for a stalled-lead
                               # recovery, the leads themselves. Pass it on as written.
                               "brief": "\n\n".join(x for x in (
                                   step.get("brief") or "", correction) if x)},
            "whole_plan": [{"title": s.get("title"), "owner": s.get("owner"),
                            "due_date": s.get("due_date"), "status": s.get("status")}
                           for s in sorted(siblings, key=lambda s: s.get("position") or 0)],
        }
        agent = CeoAgent(company["id"])
        agent._response_contract = STEP_BRIEF
        agent._tools_override = STEP_TOOLS
        agent._drafts_allowed = True
        # A step's emails wait for the founder, whatever the workspace's direct delivery
        # says - see OutreachSpecialist._sends_directly. Carried through every delegation.
        agent._hold_sends = True
        agent._max_iterations_override = 6
        agent._max_autonomous_actions = 0
        agent._max_delegations = 1
        prompt = STEP_BRIEF + "\nTHE PLAN (JSON):\n" + json.dumps(plan, ensure_ascii=False, default=str)
        reply, actions = agent.run(company, history=[], user_message=prompt)

        team = team_work(actions)
        if not team.get("files") and team.get("sections"):
            from app.agents.ceo.delegation_result import _harvest_artifacts
            team["files"] = _harvest_artifacts({"artifacts": tables_in_reply(
                company["id"], str(team["sections"]), title=str(step.get("title") or "Table"),
                role=str(step.get("team") or ""))})
        parsed = _json_object(reply)
        delegated = [a for a in actions or [] if isinstance(a, dict)
                     and a.get("type") == "department_delegated"]
        if any(a.get("outcome") == "failed" for a in delegated):
            # Raised, so `_work` marks the step blocked with this as the reason and says
            # so. A run that broke is not a result, and "done" here would be a lie the
            # founder has no way to catch.
            raise RuntimeError(f"{step['team']} could not complete the run - it broke "
                               "before producing the work. It can be run again.")
        waiting = [a for a in delegated if a.get("outcome") == "awaiting_connection"]
        if waiting:
            tools = ", ".join((p or "").replace("_", " ")
                              for p in (waiting[0].get("connect_providers") or [])) or "a tool"
            return {"status": "blocked", "team": team, "needs_founder": f"Connect {tools}.",
                    "summary": f"{step['team']} could not finish: {tools} is not connected."}
        if not team["sections"]:
            # No work came back. Whatever Alex wrote, the step is not done.
            return {"status": "blocked", "team": team,
                    "needs_founder": str(parsed.get("needs_founder") or ""),
                    "summary": str(parsed.get("summary") or "").strip()
                               or f"{step['team']} produced nothing for this step."}
        return {"status": "blocked" if parsed.get("status") == "blocked" else "done",
                "team": team,
                "summary": str(parsed.get("summary") or "").strip(),
                "needs_founder": str(parsed.get("needs_founder") or "").strip()}

    def _run_named_owner(self, company: dict, step: dict, all_steps: list[dict],
                         name: str, role: str, *, correction: str = "") -> dict:
        """Run the installed owner of one mission part without decomposing the mission."""
        from app.agents.base import MAX_DELEGATION_DEPTH
        from app.agents.ceo.delegation_result import (
            _delegation_outcome, _harvest_artifacts, _harvest_assets, _harvest_connect_suggestions)
        from app.agents.registry import agent_for
        from app.repositories.agent_repository import AgentRepository
        from app.repositories.department_repository import DepartmentRepository
        from app.repositories.initiative_repository import InitiativeRepository
        from app.services.company.guardrail_service import GuardrailService
        from app.services.company.promise_work import team_work
        from app.services.departments.mission import LEAD_ROLES

        company_id = company["id"]
        if not GuardrailService().get_guardrails(company_id).get("monitoring_enabled", True):
            raise RuntimeError("Monitoring is disabled; the named employee was not run.")
        initiative = InitiativeRepository().get_by_id(step.get("initiative_id"))
        if not initiative or initiative.get("company_id") != company_id or initiative.get("status") != "active":
            raise RuntimeError("The mission is no longer active; the named employee was not run.")
        departments = [d for d in DepartmentRepository().get_by_company(company_id) or []
                       if str(d.get("name") or "").strip().casefold() == str(step["team"]).strip().casefold()
                       and d.get("status", "active") == "active" and not d.get("is_temporary")]
        if len(departments) != 1:
            raise RuntimeError("The mission's owning department is unavailable; no employee was run.")
        department = departments[0]
        normalized_role = re.sub(r"[\s-]+", "_", role.strip().casefold())
        members = [node for node in AgentRepository().get_by_department(department["id"]) or []
                   if node.get("department_id") == department["id"] and node.get("is_active", True)
                   and str(node.get("name") or "").strip().casefold() == name.strip().casefold()
                   and re.sub(r"[\s-]+", "_", str(node.get("role") or "").strip().casefold()) == normalized_role
                   and "director" not in normalized_role and node.get("node_type") != "director"]
        if len(members) != 1:
            raise RuntimeError(f"The named owner {name} ({role}) is not uniquely installed in "
                               f"{department['name']}; no employee was run.")

        # Maximum depth makes this a leaf, even if the stored graph has children.
        # The specialist cannot turn this one task into a new department-wide plan.
        # A team lead is the one exception, one level short of it: its whole job is to hand
        # the piece on to the people it leads, who are the leaves.
        specialist = agent_for(company_id, {**members[0], "role": normalized_role},
                               depth=owner_depth(normalized_role))
        specialist._restricted = True
        specialist._leading = normalized_role in LEAD_ROLES
        specialist._drafts_allowed = True
        specialist._hold_sends = True
        context = {
            "initiative": step.get("initiative_name"),
            "assigned_step": {"title": step.get("title"), "due_date": step.get("due_date"),
                              "brief": step.get("brief") or "", "correction": correction},
            "completed_work": [{"title": row.get("title"), "owner": row.get("owner")}
                               for row in all_steps if row.get("status") == "done"
                               and row.get("initiative_id") == step.get("initiative_id")],
        }
        task = (
            "Execute ONLY the assigned mission step with your own tools. The initiative is "
            "context; do not plan, delegate or execute other parts of it. Completed work below "
            "can be read through memory or deliverable tools if needed.\n"
            "This run prepares work. Raise approval for anything that would publish, send or "
            "spend; never execute it here. Produce the requested work itself, in your reply or "
            "real files. Do not invent facts, figures or sources. If something cannot be done, "
            "keep the work you made and say precisely what is missing.\n\n"
            + _done_when_rule(step.get("brief") or "")
            + json.dumps(context, ensure_ascii=False, default=str)
        )
        result = specialist.run(task)
        files = _harvest_artifacts(result)
        output = str(result.get("output") or "").strip()
        if not files:
            files = _harvest_artifacts({"artifacts": tables_in_reply(
                company_id, output, title=str(step.get("title") or "Table"),
                role=normalized_role, department_id=department["id"])})
        connections = _harvest_connect_suggestions(result)
        outcome = _delegation_outcome(result, connections, files, _harvest_assets(result))
        # A team lead's own answer is a summary of what its people made, and often a short
        # one: measured on the SEO lead, which handed back one line about an audit and said
        # nothing of the keyword brief its other specialist had written. What its
        # specialists wrote is passed on beside it, so the founder reads their work and not
        # the lead's account of it. (Everyone else is a leaf and has none.)
        delegations = result.get("delegations") if normalized_role in LEAD_ROLES else []
        team = team_work([{"type": "department_delegated", "department": department["name"],
                          "agent": members[0].get("name"), "role": normalized_role,
                          "deliverable": output, "files": files,
                          "assets": _harvest_assets(result),
                          "delegations": delegations or []}])
        if files:
            try:
                from app.core.container import container
                container.document.register_deliverables(
                    company_id, files, department_id=department["id"],
                    made_by=members[0].get("name"), role=normalized_role)
            except Exception as exc:
                log.warning(f"named mission deliverable registration failed: {exc}")
        if output or files:
            team["work_task_id"] = record_work_task(
                company_id, step, department, members[0].get("name"), normalized_role,
                output=output, files=files, assets=_harvest_assets(result),
                delegations=delegations or [])
        if result.get("failed"):
            return {"status": "blocked", "team": team, "needs_founder": "",
                    "summary": f"{name}'s run failed; any returned work is preserved for recovery."}
        if outcome == "awaiting_connection":
            providers = ", ".join(str(item.get("provider") or "a tool") for item in connections)
            return {"status": "blocked", "team": team, "needs_founder": f"Connect {providers}.",
                    "summary": f"{name} could not finish: {providers} is not connected."}
        if not output and not files:
            return {"status": "blocked", "team": team, "needs_founder": "",
                    "summary": f"{name} produced no work for the assigned step."}
        # A brief citing pages its run never opened was marked done; the specialist now takes it back.
        if result.get("withdrawn") and not files:
            return {"status": "blocked", "team": team, "needs_founder": "", "summary": output[:400]}
        # _made_good still verifies this work before _work saves its receipt/status.
        return {"status": "done", "team": team, "needs_founder": "", "summary": ""}

    @staticmethod
    def _made_since(company_id: str, since: datetime) -> list[dict]:
        """The documents and images the workspace gained since the step started, for the
        delivery check to see beside the files the hand-off listed."""
        import uuid as _uuid
        try:
            _uuid.UUID(str(company_id))
        except ValueError:
            return []            # not a workspace id - nothing of its own to read
        from app.db.client import supabase
        made: list[dict] = []
        stamp = since.isoformat()
        try:
            docs = (supabase.table("company_documents")
                    .select("name,category,summary,extracted_text,created_at")
                    .eq("company_id", company_id).gte("created_at", stamp)
                    .order("created_at").limit(10).execute().data or [])
            for d in docs:
                made.append({"kind": "document", "name": d.get("name"),
                             "type": d.get("category"),
                             "opens_with": str(d.get("extracted_text") or d.get("summary")
                                               or "")[:1200]})
        except Exception as e:
            log.debug(f"documents made during the step unavailable: {e}")
        try:
            assets = (supabase.table("creative_assets")
                      .select("prompt,platform,style,asset_type,created_at")
                      .eq("company_id", company_id).gte("created_at", stamp)
                      .order("created_at").limit(10).execute().data or [])
            for a in assets:
                made.append({"kind": a.get("asset_type") or "image",
                             "for": a.get("platform"), "style": a.get("style"),
                             "shows": str(a.get("prompt") or "")[:200]})
        except Exception as e:
            log.debug(f"images made during the step unavailable: {e}")
        return made

    @staticmethod
    def _approvals_since(company_id: str, since: datetime) -> list[dict]:
        """What this run left waiting for the founder's yes."""
        try:
            from app.repositories.approval_repository import ApprovalRepository
            # Whole rows: the department loop reads each approval's type and lead_id to tell
            # which leads have a follow-up waiting.
            rows = ApprovalRepository().get_by_company(company_id, status="pending") or []
            return [r for r in rows if _moment(r.get("created_at")) >= since]
        except Exception as e:
            log.debug(f"approvals for the step update unavailable: {e}")
            return []

    # ── telling the founder ──────────────────────────────────────────────────

    def _tell(self, company: dict, step: dict, result: dict, approvals: list[dict],
              all_steps: list[dict]) -> dict:
        from app.services.social.digest_delivery import deliver, titled

        body, chat_body = message(step, result, approvals, all_steps)
        name = step.get("initiative_name") or "Plan"
        sent = deliver(
            company["id"], company, body, header="",
            subject=titled(company, f"{name}: {step.get('title')}"),
            # One conversation per initiative - the one it was started in, when it was
            # started from a chat (CeoAgent._start_initiative gives that chat this ref).
            kind="initiative", subject_id=str(step.get("initiative_id")),
            chat_title=name, broadcast=False, chat_body=chat_body,
            chat_message_id=step.get("report_id"),
            # A step that went fine is read in the chat and in Activity. Only one that needs
            # the founder - a yes to give, something to answer, work that got stuck - earns
            # an email of its own.
            email=bool(approvals) or bool(result.get("needs_founder")) or result.get("status") != "done")
        team = result.get("team") or {}
        settle_work_task(company["id"], team.get("work_task_id"), result.get("status") == "done")
        maker, role = first_maker(team.get("makers") or [])
        from app.services.company import activity_log
        activity_log.record(
            company.get("id"), "step_completed" if result.get("status") == "done" else "step_blocked",
            actor_type="agent", actor_name=maker or step.get("team") or "Your team",
            entity_type="step", entity_id=step.get("id"), entity_title=step.get("title"),
            metadata={k: v for k, v in {
                "role": role, "department": step.get("team"),
                "work_task_id": team.get("work_task_id"),
                "session_id": ((sent or {}).get("refs") or {}).get("chat", {}).get("session_id"),
            }.items() if v},
        )
        return sent


def message(step: dict, result: dict, approvals: list[dict],
            all_steps: list[dict]) -> tuple[str, str]:
    """(short, full). The short one goes everywhere; the full one, with the team's own
    work, goes in the chat where the founder can answer it."""
    name = step.get("initiative_name") or "the plan"
    team = result.get("team") or {}
    makers = ", ".join(team.get("makers") or []) or step.get("team") or "The team"
    if result.get("status") == "done":
        lines = [f"*{name}: \"{step.get('title')}\" is done*", f"Made by {makers}."]
        if result.get("summary"):
            lines.append(result["summary"])
    else:
        lines = [f"*{name}: \"{step.get('title')}\" is stuck*",
                 result.get("summary") or "It could not be done automatically."]
    if approvals:
        lines += ["", "*Waiting for your yes* - nothing goes out until you approve:"]
        lines += [f"- {a.get('title')}" for a in approvals[:6]]
    if result.get("needs_founder"):
        lines += ["", f"*Needs you:* {result['needs_founder']}"]

    upcoming = _next_step(step, all_steps)
    if upcoming:
        when = f" on {upcoming['due_date']}" if upcoming.get("due_date") else ""
        who = upcoming.get("owner") or "nobody yet"
        lines += ["", f"Next: \"{upcoming.get('title')}\"{when} ({who})."]
    short = "\n".join(lines)
    full = short + ("\n\n" + team["sections"] if team.get("sections") else "")
    links = file_links_markdown(team.get("files") or [])
    if links:
        full += "\n\n" + links
    return short, full


def first_maker(makers: list) -> tuple[str | None, str | None]:
    """("Cora", "content lead") from "Cora (content lead), Marketing"."""
    for raw in makers or []:
        m = re.match(r"^\s*([^(,]+?)\s*\(([^)]+)\)", str(raw))
        if m:
            return m.group(1).strip(), m.group(2).strip()
        name = str(raw).split(",")[0].strip()
        if name:
            return name, None
    return None, None


def settle_work_task(company_id: str, task_id: str | None, done: bool) -> None:
    """The step's Work item once the step is over: done, or back to pending when it got stuck.

    The item is written "in_progress" while the employee works and was never touched again, so a
    blocked step left its owner shown as "Working on: ..." on the dashboard indefinitely - three
    people "working" on a team where nothing was running.
    """
    if not task_id:
        return
    try:
        from app.repositories.task_repository import TaskRepository
        patch = ({"status": "done", "completed_at": datetime.now(timezone.utc).isoformat()} if done
                 else {"status": "pending"})
        TaskRepository().update(task_id, company_id, patch)
    except Exception as e:
        log.warning(f"work item status not settled: {type(e).__name__}")


def record_work_task(company_id: str, step: dict, department: dict, agent: str | None, role: str, *,
                     output: str, files: list, assets: list, delegations: list) -> str | None:
    """The step's work as an item on the Work page. Returns the task id, or None.

    A step handed to its named owner runs that employee directly, not through Alex's
    delegation - and only delegation wrote a task. So the work existed (its files were in
    Documents, its update was in the chat) and Work said "No active work". One task per
    step: a second run of the same step (the retry for missing work) updates it.
    """
    from uuid import UUID
    try:
        UUID(str(company_id))
    except ValueError:
        return None          # not a real workspace id: nothing to write against
    from app.db.client import supabase
    from app.repositories.task_repository import TaskRepository
    step_id = str(step.get("id") or "")
    payload = {
        "title": f"[{department.get('name')}] {str(step.get('title') or 'Plan step')[:110]}",
        "description": str(step.get("brief") or step.get("title") or "")[:4000],
        "status": "in_progress",
        "workspace_status": "active",
        "source": "delegation",
        "assigned_to": agent,
        "department_id": department.get("id"),
        "output": {"deliverable": (output or "")[:6000], "agent": agent, "role": role,
                   "delegations": delegations or [], "assets": assets or [], "files": files or [],
                   "initiative_step_id": step_id,
                   "initiative": step.get("initiative_name")},
    }
    try:
        existing = []
        if step_id:
            existing = (supabase.table("tasks").select("id").eq("company_id", company_id)
                        .eq("output->>initiative_step_id", step_id).limit(1).execute().data or [])
        repo = TaskRepository()
        if existing:
            row = repo.update(existing[0]["id"], company_id, {k: v for k, v in payload.items() if k != "status"})
        else:
            row = repo.create(company_id, payload)
        return (row or {}).get("id")
    except Exception as e:  # the step's own result stands; Work is a view of it
        log.warning(f"mission step work not recorded on Work: {e}")
        return None


_CSV_BLOCK = re.compile(r"```[ \t]*csv[ \t]*\n(.*?)```", re.S | re.I)


def tables_in_reply(company_id: str, output: str, *, title: str, role: str,
                    department_id: str | None = None) -> list[dict]:
    """A CSV written into the reply, saved as a spreadsheet - asked for one, the founder got rows of text to copy."""
    import csv
    import io
    manifests = []
    for block in _CSV_BLOCK.findall(output or "")[:3]:
        rows = [r for r in csv.reader(io.StringIO(block.strip())) if any(c.strip() for c in r)]
        if len(rows) < 2 or len(rows[0]) < 2:
            continue
        try:
            from app.services.analytics.research_deliverable_service import ResearchDeliverableService
            manifests.append(ResearchDeliverableService().write_table(
                company_id, agent_role=role, department_id=department_id,
                title=title[:80] + (f" ({len(manifests) + 1})" if manifests else ""),
                headers=rows[0], rows=rows[1:]))
        except Exception as exc:
            log.warning(f"a table in the reply was not saved as a file: {exc}")
    return manifests


def file_links_markdown(files: list) -> str:
    """The team's files as links the founder can open, from the chat.

    The team writes "Files: a.html, b.xlsx" into its own text, which is only names: the
    files sit behind the founder's login, so there was nothing to click. These go to the
    app's own file page, which fetches the file with the founder's session. One link per
    file, newest copy only, at most eight.
    """
    from urllib.parse import urlencode
    from app.core.config import FRONTEND_URL
    seen: set[tuple[str, str]] = set()
    lines: list[str] = []
    for f in files:
        if not isinstance(f, dict):
            continue
        report, name = str(f.get("report_id") or ""), str(f.get("name") or "")
        if not report or not name or (report, name) in seen:
            continue
        seen.add((report, name))
        label = str(f.get("title") or name).replace("[", "(").replace("]", ")")
        kind = str(f.get("format") or name.rsplit(".", 1)[-1]).upper()
        url = f"{FRONTEND_URL}/deliverable?{urlencode({'report': report, 'name': name})}"
        lines.append(f"- [{label} ({kind})]({url})")
        if len(lines) >= 8:
            break
    return ("**Open the files**\n" + "\n".join(lines)) if lines else ""


def _next_step(step: dict, all_steps: list[dict]) -> dict | None:
    rest = [s for s in all_steps
            if s.get("initiative_id") == step.get("initiative_id")
            and s.get("id") != step.get("id") and s.get("status") in ("pending", "in_progress")]
    rest.sort(key=lambda s: (str(s.get("due_date") or "9999"), s.get("position") or 0))
    return rest[0] if rest else None


def _json_object(text: str | None) -> dict:
    """Alex's status line, or {} - never a guess at what a broken one meant."""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = raw[4:].strip() if raw.lower().startswith("json") else raw.strip()
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except ValueError:
        start, end = raw.find("{"), raw.rfind("}")
        if 0 <= start < end:
            try:
                value = json.loads(raw[start:end + 1])
                return value if isinstance(value, dict) else {}
            except ValueError:
                return {}
        return {}
