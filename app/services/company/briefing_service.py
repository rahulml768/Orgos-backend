"""
Briefing Service - Alex's proactive heartbeat.

Compiles a company's current state (overdue tasks, open follow-ups, pending
approvals, stale work) into a short daily briefing written in Alex's voice.
Used by the scheduler (auto, daily) and the manual /briefings/generate endpoint.
"""

import re

from app.repositories.briefing_repository import BriefingRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.commitment_repository import CommitmentRepository
from app.repositories.approval_repository import ApprovalRepository
from app.repositories.company_repository import CompanyRepository
from app.repositories.okr_repository import OkrRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class BriefingService:

    def __init__(self):
        self._briefings = BriefingRepository()
        self._tasks = TaskRepository()
        self._commitments = CommitmentRepository()
        self._approvals = ApprovalRepository()
        self._companies = CompanyRepository()
        self._okrs = OkrRepository()

    # ── Public API ────────────────────────────────────────────────────────────

    def get_latest(self, company_id: str) -> dict | None:
        briefing = self._briefings.get_latest(company_id)
        if briefing:
            self._briefings.mark_opened(briefing["id"])
        return briefing

    def generate(self, company_id: str, user_id: str, force: bool = False) -> dict | None:
        """Build + persist a briefing. Returns the saved row (or None on failure)."""
        data = self._gather(company_id)
        carried = self._carried_today(company_id, data.get("company"))

        # Skip empty briefings on the auto path - nothing worth pinging about - unless it carries
        # Alex's update or the weekly review: those go to the inbox only inside this email.
        if not force and not data["has_content"] and not carried:
            # ...except once. A workspace signed up yesterday has no tasks, no approvals
            # and nothing overdue, so this returned None every morning and the founder's
            # first week was silence - from the product whose whole promise is that
            # somebody is minding the shop. It is also the week they decide whether this
            # is real. The signals for that briefing already exist and were going unread:
            # the crawl of their own site knows what it fails to state, and there is a
            # question waiting on them. Sent ONCE, never as a daily drip - see
            # _starter_signals.
            starter = self._starter_signals(company_id, data)
            if not starter:
                return None
            data = {**data, "starter": starter, "has_content": True}

        content = self._compose(company_id, data)
        saved = self._briefings.save(
            company_id=company_id,
            user_id=user_id,
            content=content,
            approvals_count=data["pending_approvals"],
            tasks_count=data["open_tasks"],
        )
        if saved:
            log.info(f"Briefing generated: company={company_id}")
            # Marked only on a save, so a failed send is retried tomorrow rather than
            # spending the one starter briefing on nothing.
            if data.get("starter"):
                self._mark_starter_sent(company_id)
            # The morning briefing went to Slack and NOWHERE else - no email, no WhatsApp,
            # no chat thread to answer it in. So a founder whose workspace has no Slack link
            # (or whose Slack link is to a different workspace than the bot token's) received
            # the briefing precisely nowhere, and slack_service.notify returns without a word
            # in that case. That is the whole of "the daily brief never arrives".
            #
            # Routed through the shared fan-out now, the same one the proactive digest uses,
            # so a channel cannot be missing from one kind of unprompted mail and present in
            # the other. save_in_app=False because the row above IS the in-app copy.
            try:
                from app.services.social.digest_delivery import deliver, titled

                # _gather's company lookup is best-effort and can come back empty; the
                # fan-out needs an owner_id or it silently drops email AND WhatsApp.
                co = dict(data.get("company") or {})
                co.setdefault("owner_id", user_id)
                took = deliver(
                    company_id, co, content,
                    header=f":sunrise: *{titled(co, 'morning briefing')}*\n\n",
                    subject=titled(co, "morning briefing" + (" + weekly review" if "weekly" in carried else "")),
                    kind="daily", want_thread=True, save_in_app=False,
                    chat_title="Morning briefing",
                    # One email a morning: this one, with what Alex did and the week's review
                    # under it. Each still reaches the chat, the app and Slack on its own.
                    email_body=("\n\n".join([content, *carried.values()]) if carried else None),
                )
                log.info(f"Briefing delivered: company={company_id} "
                         f"{ {k: v for k, v in took.items() if k != 'refs'} }")
            except Exception as e:
                log.warning(f"Briefing delivery failed for {company_id}: {e}")
        return saved

    def generate_for_all_companies(self, briefing_hour: int | None = None) -> int:
        """Scheduler entry point - one briefing per company that hasn't had one today.

        The hour is checked per company, not once for everybody: the server runs on UTC,
        and a "morning" briefing sent on the server's morning reaches Asia/Kolkata in the
        afternoon and California in the middle of the night.
        """
        count = 0
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"Briefing scheduler: could not list companies: {e}")
            return 0

        for c in companies:
            cid = c.get("id")
            owner = c.get("owner_id")
            if not cid or not owner:
                continue
            if briefing_hour is not None:
                from app.services.company.company_clock import is_past_local_hour

                if not is_past_local_hour(cid, briefing_hour, company=c):
                    continue
            if self._briefings.exists_today(cid, company=c):
                continue
            # Not on the day it was made: the briefing is called a morning one, and a workspace
            # set up in the evening was sent it that evening. Its first arrives the next morning.
            if briefing_hour is not None:
                from app.services.company.company_clock import created_on_local_day

                if created_on_local_day(cid, company=c):
                    continue
            try:
                if self.generate(cid, owner):
                    count += 1
            except Exception as e:
                log.warning(f"Briefing scheduler: failed for company {cid}: {e}")
        if count:
            log.info(f"Briefing scheduler: generated {count} briefing(s)")
        return count

    # ── Internals ─────────────────────────────────────────────────────────────

    def _gather(self, company_id: str) -> dict:
        overview = {}
        try:
            overview = self._tasks.get_overview(company_id)
        except Exception as e:
            log.warning(f"Briefing gather tasks failed: {e}")

        overdue = overview.get("overdue", []) or []
        stale = overview.get("stale", []) or []
        by_status = overview.get("by_status", {}) or {}
        open_tasks = by_status.get("pending", 0) + by_status.get("in_progress", 0) + len(overdue)

        try:
            commitments = self._commitments.get_open(company_id)
        except Exception:
            commitments = []

        try:
            pending_approvals = self._approvals.count_pending(company_id)
        except Exception:
            pending_approvals = 0

        try:
            company = self._companies.get_by_id(company_id) or {}
        except Exception:
            company = {}

        try:
            okrs = self._okrs.get_okrs(company_id)
        except Exception:
            okrs = []

        # What Alex asked and is still waiting to hear back on. Deliberately NOT part of
        # has_content: a question is a reason to mention something in a briefing that is
        # going out anyway, not a reason to send one every morning until they answer -
        # that is the nagging the open_questions table exists to prevent.
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository

            questions = OpenQuestionRepository().unanswered(company_id)
        except Exception:
            questions = []

        try:
            from app.repositories.department_repository import DepartmentRepository

            departments = DepartmentRepository().get_by_company(company_id) or []
        except Exception:
            departments = []

        meetings = self._todays_meetings(company_id, company)

        # What the teams actually did, from their own records - missions, their runs, the
        # emails that went out, what bounced, what they are asking the founder. Measured:
        # the morning after Sales found 31 companies, sent four emails and followed one up,
        # the briefing led with "Weekly Review Preparation is 9 days overdue" - a task filed
        # by hand weeks earlier - and said nothing of any of it.
        team = self._team_since_yesterday(company_id, since=self._last_daily_at(company_id))

        # A day with meetings in it is worth a briefing even when every task is clear -
        # otherwise the one morning the founder most needs their schedule is the morning
        # this decides there is nothing to say.
        has_content = bool(
            overdue or commitments or pending_approvals or stale or open_tasks > 0
            or meetings or team.get("done") or team.get("asks"),
        )
        has_content = has_content or bool(team.get('marketing_work_present'))
        return {
            "overdue": overdue,
            "stale": stale,
            "commitments": commitments,
            "pending_approvals": pending_approvals,
            "open_tasks": open_tasks,
            "by_status": by_status,
            "company": company,
            "okrs": okrs,
            "questions": questions,
            "departments": departments,
            "meetings": meetings,
            "team": team,
            "has_content": has_content,
        }

    @staticmethod
    def _last_daily_at(company_id: str):
        """When the last morning briefing went out, or None. What came before it was already told."""
        try:
            from app.db.client import supabase
            from app.services.company.team_activity import _when
            rows = (supabase.table("daily_briefings").select("sent_at,kind").eq("company_id", company_id)
                    .order("sent_at", desc=True).limit(20).execute().data or [])
            return next((_when(r.get("sent_at")) for r in rows if (r.get("kind") or "daily") == "daily"), None)
        except Exception as e:
            log.debug(f"Briefing: last daily unreadable: {e}")
            return None

    @staticmethod
    def _team_since_yesterday(company_id: str, since=None) -> dict:
        """The teams' own record since the last briefing, as plain lines. {} when unreadable.

        Since the last briefing, not since yesterday: a step handed back at 00:11 was "00:11 today"
        in one morning's briefing and was there again the next morning."""
        try:
            from app.services.company.team_activity import team_activity, _when
            record = team_activity(company_id, days=2)
        except Exception as e:
            log.warning(f"Briefing: team activity unavailable: {e}")
            return {}

        def new(item: dict) -> bool:
            moment = _when(item.get("at"))
            if since and moment:
                return moment > since
            return str(item.get("when") or "").startswith(("today", "yesterday"))
        done: list[str] = []
        for name, dept in (record.get("departments") or {}).items():
            for run in dept.get("runs") or []:
                if new(run):
                    line = f"{name} {run.get('what')} -> {run.get('outcome')} ({run.get('when')})"
                    extra = run.get("why") or run.get("error")
                    if run.get("found"):
                        line += f"; found {', '.join(run['found'][:4])}"
                    if extra:
                        line += f"; {str(extra)[:140]}"
                    done.append(line)
            for mail in dept.get("emails_sent") or []:
                if new(mail):
                    done.append(f"{name} emailed {mail.get('company') or mail.get('to')} "
                                f"({mail.get('to')}): '{str(mail.get('subject'))[:70]}' - "
                                f"{mail.get('status')} ({mail.get('when')})")
        for mission in record.get("missions") or []:
            for step in mission.get("steps") or []:
                back = step.get("returned") or {}
                if new(back):
                    done.append(f"Mission '{mission.get('name')}': {step.get('owner')} handed back "
                                f"'{str(step.get('title'))[:70]}' ({back.get('when')}); step status: {step.get('status')}")
        waiting = record.get("waiting_on_founder") or {}
        asks = [f"{q.get('department')} asks: {q.get('asks')} (since {q.get('since')})"
                for q in waiting.get("department_questions") or []]
        outreach = record.get("outreach_so_far") or {}
        results = ""
        if outreach.get("emailed"):
            from app.services.departments.learning import outreach_lines
            results = outreach_lines(outreach)
        from app.services.departments.marketing_evidence import summary as marketing_summary, has_work
        return {"done": done[:15], "asks": asks, "outreach": results,
                "approvals": waiting.get("approvals") or [],
                "marketing_evidence": marketing_summary(record),
                "marketing_work_present": has_work(record),
                "heartbeat": record.get("heartbeat") or {}}

    def _todays_meetings(self, company_id: str, company: dict | None) -> list[dict]:
        """What is on the calendar for the rest of the founder's day.

        TODAY IS THEIR TODAY. Measured in the company's own timezone, not the server's: a
        briefing that fires at 09:00 in Kolkata and reads a UTC day would start its window
        at 05:30 local and end it at 05:29 the next morning - so the last meetings of the
        evening would be filed under tomorrow and never mentioned.

        FROM NOW, NOT FROM MIDNIGHT. A schedule that opens with two meetings that already
        happened is a schedule the founder has to filter, and the briefing exists to save
        exactly that work.

        WHAT COUNTS AS A MEETING is `MeetingPrepService`'s test, reused rather than
        rewritten - an all-day marker is not something you walk into, and an event whose
        only attendee is the founder is focus time. Two definitions of "a meeting" in one
        product is two answers to "what's on today", and the founder would meet both.
        """
        try:
            from datetime import time

            from app.services.company.company_clock import local_now
            from app.services.scheduling.meeting_prep_service import MeetingPrepService

            now = local_now(company_id, company=company)
            end = now.replace(hour=23, minute=59, second=59, microsecond=0)
            prep = MeetingPrepService()
            owner = prep._owner_email(company or {})
            rows = prep._meetings_between(company_id, now, end)
            return [r for r in rows if prep._is_real_meeting(r, owner)][:8]
        except Exception as e:
            # A calendar that cannot be read must not cost the whole briefing.
            log.warning(f"Briefing gather meetings failed: {e}")
            return []

    #: The one-shot marker. Same shape the proactive pass uses for its daily marker - a
    #: dated row rather than a flag column, so no migration and no new table.
    _STARTER_MARKER = "briefing_starter_sent"

    def _starter_signals(self, company_id: str, data: dict) -> list[str]:
        """What is worth saying to a company that has not started working yet.

        Strictly things already on file, gathered by something else, and currently read by
        nobody: the fact sheet the signup crawl wrote about their own site (which records
        what the site does NOT state - the questions their customers ask), and whatever
        Alex is waiting on them to answer. No new crawls, no model call, nothing invented.

        Returns [] when there is nothing real to say, or when this has been sent before.
        The bar for unprompted mail on day one is that it tells them something they did
        not know; a cheerful welcome that says nothing teaches them to ignore the next one.
        """
        if self._starter_already_sent(company_id):
            return []

        lines: list[str] = []
        company = data.get("company") or {}

        # The crawl writes "<heading>: NOT STATED" for anything the site is silent on -
        # our own format, so this reads it rather than guessing at prose. Those gaps are
        # the most useful thing we know on day one: a pricing page that states no price is
        # a question every visitor has to email to ask.
        gaps = [
            line.lstrip("- ").split(":")[0].strip()
            for line in (company.get("knowledge") or "").splitlines()
            if line.strip().rstrip(".").upper().endswith("NOT STATED")
        ]
        if gaps:
            lines.append(
                f"THEIR OWN SITE DOES NOT STATE: {', '.join(gaps[:6])} - taken from the "
                f"crawl of {company.get('website') or 'their site'} at signup. Every one "
                "of these is something a buyer has to ask before they can decide."
            )

        if not (data.get("departments") or []):
            lines.append(
                "NO TEAMS INSTALLED YET - nothing is running on its own. Alex can still "
                "research, analyse and write on his own; a team is what makes that "
                "repeat without being asked."
            )

        # Open questions are not added here - _structured_summary carries them for every
        # briefing. But they do count towards whether this one is worth sending.
        substantive = bool(gaps or data.get("questions"))
        # One thing they did not know is a briefing; "no teams installed" on its own is a
        # settings screen, and mailing that on day one teaches them to ignore the next.
        return lines if substantive else []

    def _starter_already_sent(self, company_id: str) -> bool:
        try:
            from app.repositories.memory_repository import MemoryRepository

            return bool(MemoryRepository().get_by_type(company_id, self._STARTER_MARKER, limit=1))
        except Exception:
            # Unreadable marker: assume sent. Sending a second welcome is worse than
            # sending none, and the ordinary briefing takes over the moment work exists.
            return True

    def _mark_starter_sent(self, company_id: str) -> None:
        try:
            from datetime import datetime, timezone
            from app.repositories.memory_repository import MemoryRepository

            MemoryRepository().save(
                company_id, self._STARTER_MARKER, title=None,
                content=datetime.now(timezone.utc).date().isoformat(), source="briefing")
        except Exception as e:
            log.debug(f"starter briefing marker skipped: {e}")

    def _compose(self, company_id: str, data: dict) -> str:
        """Write the briefing. Try Alex's LLM voice; fall back to a clean template."""
        structured = self._structured_summary(data)
        prior = self._prior_briefing_excerpt(company_id)
        llm_text = (self._llm_briefing(structured, prior=prior)
                    if data["has_content"] else None)
        if llm_text:
            llm_text = self._without_copied_times(self._without_empty_items(llm_text), structured) or None
        if llm_text:
            llm_text = self._top_needs(llm_text)
        body = llm_text or self._template_briefing(data)
        evidence = (data.get('team') or {}).get('marketing_evidence')
        return body + ('\n\n' + evidence if evidence else '')

    #: The most the morning asks of the founder at once. A list of six is a list nobody
    #: starts; three, most important first, is a morning. The rest wait in the app.
    TOP_NEEDS = 3
    _NEEDS_HEADING = re.compile(r"^\s*[•\-]?\s*\*\*?\s*needs you\s*\*\*?\s*(?:[-–—:]\s*.*)?$", re.I)
    _ANY_HEADING = re.compile(r"^\s*[•\-]?\s*\*\*?[^*\n]{2,60}?\*\*?\s*(?:[-–—:]\s*.*)?$")
    _ITEM = re.compile(r"^\s{0,1}[-•]\s+\S")

    @classmethod
    def _top_needs(cls, text: str) -> str:
        """Keep the first three items under *Needs you* and say how many more are waiting.

        The count goes on the heading, not as a fourth line: a heading's trailing text is not
        an item, so the subject ("3 things need you") and the body agree. Lines under an item
        that are not items themselves belong to it and stay with it.
        """
        lines = (text or "").splitlines()
        start = next((i for i, ln in enumerate(lines) if cls._NEEDS_HEADING.match(ln)), None)
        if start is None:
            return text
        end = next((j for j in range(start + 1, len(lines))
                    if cls._ANY_HEADING.match(lines[j]) and not cls._ITEM.match(lines[j])), len(lines))
        items: list[list[str]] = []
        tail: list[str] = []                       # blank lines closing the section
        for ln in lines[start + 1:end]:
            # The digest parser's rule, so the body and the subject count alike: a line
            # indented three spaces belongs to the item above; anything else is an item.
            if cls._ITEM.match(ln) or (ln.strip() and not re.match(r"^\s{3,}", ln)):
                items.append([ln])
            elif not ln.strip():
                tail.append(ln)
            elif items:
                items[-1].extend(tail + [ln])
                tail = []
        if len(items) <= cls.TOP_NEEDS:
            return text
        more = len(items) - cls.TOP_NEEDS
        # Short on purpose: past 60 characters the digest parser reads a heading as a sentence,
        # and the section - with its count in the subject line - disappears.
        heading = f"*Needs you* - the top three; {more} more in Agentra"
        kept = [ln for item in items[:cls.TOP_NEEDS] for ln in item]
        return "\n".join(lines[:start] + [heading] + kept + (tail or [""]) + lines[end:]).rstrip()

    #: What the other morning passes send to every channel but the inbox; this email carries them.
    CARRIED_KINDS = ("proactive", "weekly")

    def _carried_today(self, company_id: str, company: dict | None) -> dict[str, str]:
        """Alex's update and the weekly review, as they went out today - {kind: text}.

        Each used to be an email of its own: two every morning, three minutes apart, and on the
        review's day three in seven minutes - one of them saying five things needed the founder
        and the other two that nothing did. They now reach the inbox only inside this one."""
        from datetime import datetime as _dt

        from app.services.company.company_clock import local_now
        try:
            now = local_now(company_id, company=company)
            rows = self._briefings.list_recent(company_id, limit=12)
        except Exception as e:
            log.debug(f"Briefing: today's other digests unreadable: {e}")
            return {}
        out: dict[str, str] = {}
        for row in rows:
            kind = row.get("kind")
            if kind not in self.CARRIED_KINDS or kind in out:
                continue
            try:
                sent = _dt.fromisoformat(str(row.get("sent_at") or "").replace("Z", "+00:00"))
            except ValueError:
                continue
            if sent.tzinfo is None or sent.astimezone(now.tzinfo).date() != now.date():
                continue
            text = "\n".join(line for line in str(row.get("content") or "").splitlines()
                             if not line.strip().startswith("Continue this:")).strip()
            if text:
                out[kind] = text
        return {kind: out[kind] for kind in self.CARRIED_KINDS if kind in out}

    #: An item that only says there is nothing: "- (No new work confirmed as started today.)".
    _EMPTY_ITEM = re.compile(r"^\s*[-•]?\s*\*?\(\s*(?:no|none|nothing)\b[^)]*\)\*?\.?\s*$", re.I)

    @classmethod
    def _without_empty_items(cls, text: str) -> str:
        """Drop items that say there is nothing, and a heading they leave with no item under it."""
        lines = (text or "").splitlines()
        keep = [not cls._EMPTY_ITEM.match(ln) for ln in lines]
        for i, ln in enumerate(lines):
            s = ln.strip()
            if not (s.startswith("*") and s.endswith("*") and len(s) > 2):
                continue
            j, emptied = i + 1, False
            while j < len(lines) and (not lines[j].strip() or not keep[j]):
                emptied, j = emptied or not keep[j], j + 1
            if emptied and not re.match(r"^\s*[-•]\s", lines[j] if j < len(lines) else ""):
                keep[i] = False
        return re.sub(r"\n{3,}", "\n\n", "\n".join(ln for ln, k in zip(lines, keep) if k))

    #: A time as the team records say it: "yesterday 21:06", "today 09:12", "2 days ago 18:40".
    _SPOKEN_TIME = re.compile(r"\b(?:today|yesterday|\d+\s+days\s+ago)\s+\d{1,2}:\d{2}\b", re.I)

    @classmethod
    def _without_copied_times(cls, text: str, structured: str) -> str:
        """The briefing without the lines that carry a time today's records do not have.

        Shown yesterday's briefing so as not to repeat it, the model repeated it: two mornings
        running, "What the teams did" listed the same work "(yesterday 21:06)" - true the first
        morning and copied the second, when that work was two days old. A spoken time that is not
        in today's records can only have come from yesterday's text. A heading left with nothing
        under it goes too."""
        known = {m.group(0).lower() for m in cls._SPOKEN_TIME.finditer(structured or "")}
        lines = []
        for line in (text or "").splitlines():
            said = [m.group(0).lower() for m in cls._SPOKEN_TIME.finditer(line)]
            if said and not any(s in known for s in said):
                continue
            lines.append(line)
        out: list[str] = []
        for i, line in enumerate(lines):
            heading = line.strip().startswith("*") and line.strip().endswith("*") and len(line.strip()) > 2
            rest = next((l for l in lines[i + 1:] if l.strip()), "")
            if heading and (not rest or (rest.strip().startswith("*") and rest.strip().endswith("*"))):
                continue
            out.append(line)
        return "\n".join(out).strip()

    def _prior_briefing_excerpt(self, company_id: str) -> str:
        """Most recent morning briefing already sent - novelty ground truth."""
        try:
            rows = self._briefings.list_recent(company_id, limit=8)
        except Exception:
            return ""
        for row in rows:
            if (row.get("kind") or "daily") != "daily":
                continue
            body = (row.get("content") or "").strip()
            if not body:
                continue
            return body if len(body) <= 1600 else body[:1600] + "…"
        return ""

    @staticmethod
    def _meeting_line(row: dict, company: dict) -> str:
        """`14:30 - Pricing review - with rachel@bettercup.com.au`.

        The TIME is the point, so it leads, and it is rendered in the company's zone - the
        stored value is UTC and "meeting at 09:00" written to a founder in Kolkata about a
        14:30 call is worse than not telling them at all.

        WHO comes from the attendee list rather than the title. A calendar title is whatever
        the organiser typed, and half of them say "Intro call" - which answers nothing on a
        morning with three of them.
        """
        from app.services.company.company_clock import company_timezone

        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        when = ""
        try:
            from datetime import datetime
            from zoneinfo import ZoneInfo

            stamp = str(row.get("scheduled_at") or "")
            if stamp:
                dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                zone = company_timezone(company.get("id") or "", company=company)
                if zone:
                    dt = dt.astimezone(ZoneInfo(zone))
                when = dt.strftime("%H:%M")
        except Exception:
            # A time we cannot read is left out rather than guessed - the title and the
            # attendees still say what it is, and a wrong time sends someone to the wrong
            # hour with complete confidence.
            when = ""

        title = str(row.get("title") or "Meeting").strip()[:70]
        people = [a for a in (meta.get("attendees") or [])
                  if str(a or "").strip()
                  and str(a).strip().lower() not in BriefingService._our_addresses(company)]
        with_who = f" - with {', '.join(people[:3])}" if people else ""
        return f"{when + ' - ' if when else ''}{title}{with_who}"

    @staticmethod
    def _our_addresses(company: dict) -> set[str]:
        """Every address that is US, so "with ..." names the other side only.

        NOT just the owner's profile email, which is the assumption this replaces. Measured
        on the connected workspace: the profile carries a personal gmail while every meeting
        invites the work address on the company domain - so the founder was listed as an
        attendee of their own meetings, and read "with rahul@..., rachel@..." about a call
        they are obviously on.

        `known_addresses` is the list the reply path already maintains for deciding which
        address an email may be sent FROM, which makes it the same question asked once: what
        does this company answer to. Falls back to the profile email when nothing is
        connected yet.
        """
        found = set()
        cid = str(company.get("id") or "")
        if cid:
            try:
                from app.services.inbox.reply_identity_service import ReplyIdentityService
                found = {a.lower() for a in ReplyIdentityService().known_addresses(cid) if a}
            except Exception as e:
                log.debug(f"briefing: known addresses lookup skipped: {e}")
        try:
            from app.services.scheduling.meeting_prep_service import MeetingPrepService
            owner = (MeetingPrepService()._owner_email(company) or "").strip().lower()
            if owner:
                found.add(owner)
        except Exception:
            pass
        return found

    def _structured_summary(self, data: dict) -> str:
        parts: list[str] = []

        # The teams' own records first: what happened is the news; the task list is not.
        team = data.get("team") or {}
        if team.get("asks"):
            parts.append("YOUR TEAMS ARE ASKING YOU (unanswered):\n" +
                         "\n".join(f"  - {a}" for a in team["asks"]))
        if team.get("done"):
            parts.append("WHAT THE TEAMS DID SINCE YESTERDAY (from their own records):\n" +
                         "\n".join(f"  - {d}" for d in team["done"]))
        if team.get("outreach"):
            parts.append("WHAT SALES' EMAILS HAVE LED TO SO FAR:\n" + team["outreach"])

        company = data.get("company") or {}
        ctx: list[str] = []
        if company.get("name"):
            ctx.append(f"Company: {company['name']}")
        if company.get("industry"):
            ctx.append(f"Industry: {company['industry']}")
        if company.get("description"):
            ctx.append(f"About: {str(company['description'])[:300]}")
        if ctx:
            parts.append(" | ".join(ctx))

        # Strategy first - the briefing should read against goals, not just task counts.
        for o in (data.get("okrs") or [])[:3]:
            tf = f" [{o.get('timeframe')}]" if o.get("timeframe") else ""
            line = f"GOAL: {o.get('title')}{tf} - {o.get('progress', 0)}% overall"
            for k in (o.get("key_results") or [])[:4]:
                target = k.get("target_value")
                current = k.get("current_value")
                unit = k.get("unit") or ""
                metric = (
                    f" (at {current} of {target} {unit})".replace("  ", " ").rstrip()
                    if target is not None else ""
                )
                line += f"\n  - {k.get('description')}{metric} - {k.get('progress', 0)}%"
            parts.append(line)

        # The schedule ahead of the task list: a founder reading this at 09:00 can still
        # move their morning, and cannot move a task that was already overdue yesterday.
        if data.get("meetings"):
            lines = [self._meeting_line(m, data.get("company") or {})
                     for m in data["meetings"]]
            parts.append("TODAY'S MEETINGS ({}):\n{}".format(
                len(data["meetings"]), "\n".join(f"  - {l}" for l in lines if l)))

        if data["overdue"]:
            items = "; ".join(
                f"{t.get('title')} ({t.get('days_overdue', 0)}d overdue)"
                for t in data["overdue"][:5]
            )
            parts.append(f"OVERDUE TASKS ({len(data['overdue'])}): {items}")
        if data["commitments"]:
            items = "; ".join(c.get("description", "") for c in data["commitments"][:5])
            parts.append(f"OPEN FOLLOW-UPS ({len(data['commitments'])}): {items}")
        if data["pending_approvals"]:
            listed = "; ".join(
                (f"{a['count']} approvals like '{a.get('title')}'" if (a.get("count") or 1) > 1
                 else f"'{a.get('title')}'") + f" (waiting {a.get('waiting_days')} days)"
                for a in (data.get("team") or {}).get("approvals") or [] if a.get("title"))
            parts.append(f"PENDING APPROVALS ({data['pending_approvals']}), oldest first - each waits on the "
                         f"founder's yes, and is said once, under Needs you, even where a task for the same "
                         f"work is overdue: {listed}" if listed else f"PENDING APPROVALS: {data['pending_approvals']}")
        if data["open_tasks"] and not data["overdue"]:
            parts.append(f"OPEN TASKS IN PROGRESS: {data['open_tasks']}")
        if data["stale"]:
            items = "; ".join(
                f"{t.get('title')} ({t.get('age_days', 0)}d old)"
                for t in data["stale"][:5]
            )
            parts.append(f"STALE TASKS ({len(data['stale'])}): {items}")
        # Answered questions close themselves, so anything still here is genuinely blocked
        # on the founder - the briefing is the right place to raise it once more.
        for q in (data.get("questions") or [])[:2]:
            parts.append(f"WAITING ON THEM: {q.get('question', '')}")
        parts.extend(data.get("starter") or [])
        return "\n".join(parts)

    _BRIEFING_SYSTEM = (
        "Write this morning briefing in English, including all headings and summaries. "
        "Do not mirror the language of source data, historical chat, remembered language "
        "preferences or yesterday's briefing. Preserve proper names, URLs and exact quotes.\n\n"
        "You are Alex, Chief of Staff at this company, writing the founder's morning "
        "briefing. This is the first thing they read today, so it has to be worth the "
        "60 seconds - you are their operator, not a task counter.\n\n"
        "WHAT THE TEAMS DID AND WHAT THEY ARE ASKING come from the teams' own records and "
        "are the news: lead with them. A question a team is waiting on belongs under *Needs "
        "you*. The task list is filed and closed by hand and lags the work - never report a "
        "task as stalled or overdue when the teams' records show that work moved.\n\n"
        "The state below is everything you know: the company, its active goals and how "
        "far along each one is, plus what is overdue, stale, waiting on approval, or "
        "still open. Read ACROSS it, don't just list it. A count is not an insight - "
        '"3 tasks overdue" is what a dashboard says; what a chief of staff says is which '
        "of those actually threatens something that matters, and why.\n\n"
        "So: lead with the one thing that most deserves their attention today, and say "
        "why it matters in the same breath - tie it to a goal, a number, or a deadline "
        "wherever the state lets you. If daily work has drifted away from a goal that is "
        "stalling, name that. If something has been sitting untouched long enough that it "
        "is quietly dead, say so and suggest dropping it. Then cover the rest briefly. "
        "Close with ONE concrete next action you'd take first.\n\n"
        "Ground every claim in the state given. Never invent a number, a deadline, a "
        "customer, or a fact that is not there - if the state doesn't say it, you don't "
        "know it. If there is genuinely nothing urgent, say that plainly and point at the "
        "most useful thing to do with the open room; do not manufacture alarm.\n\n"
        "WRITE IT IN LABELLED PARTS. This used to say 'no headers, 4-6 short lines', and "
        "the model obeyed - which is how every briefing arrived as one paragraph. The "
        "headings are not decoration: the founder's email builds its layout from them, the "
        "subject line counts what needs them from them, and the app groups by them. A "
        "briefing written as prose does not degrade to a plainer one, it degrades to a "
        "FALSE one - measured, four in five went out titled 'nothing needs you' over a body "
        "naming two waiting approvals.\n\n"
        "EACH HEADING IS WRAPPED IN ASTERISKS, exactly like *Needs you* - on its own line, "
        "nothing else on it. The asterisks are what the email and the app match on; a "
        "heading written as plain text, or as 'Needs you -', is not read as a heading at "
        "all and the whole briefing falls back to being one block. Then a dash in front of "
        "each item under it.\n\n"
        "Use only the parts you actually have something for, each on its own line, in this "
        "order:\n"
        "  *Today* - the schedule, if there is one. Times as given, who each meeting is "
        "with. Nothing else belongs here.\n"
        "  *Needs you* - things only THEY can do: a decision, an approval, a fact nobody "
        "else has. Never your own work. The most important first, and at most three: "
        "the rest wait in the app, and only the top three are shown. A pending approval is named "
        "with how long it has waited, and the parts of one sequence or campaign are ONE item "
        "('the 3 welcome emails, waiting 15 days'). Work waiting in an approval is said once, "
        "here: an overdue task for that same work is not *At risk*.\n"
        "  *What the teams did* - what the teams' own records say happened since the last "
        "briefing: emails sent (and any that bounced), companies found, mission steps handed "
        "back, what stopped them. Facts from the records only, the few that matter most, each "
        "with its time exactly as the record gives it ('yesterday 00:11' is never 'today'). "
        "Work is queued, scheduled, in review or waiting for a final version only when a "
        "record says so - a draft in a file is a draft in a file.\n"
        "  *At risk* - what is quietly going wrong: a goal stalling, something overdue long "
        "enough to be dead, a deadline that will not hold.\n"
        "  *Next* - verified work already underway, with you or a specialist as its "
        "subject. This composer cannot execute or schedule work. Include this section only "
        "when today's data confirms the work has started; never invent a promise to draft, "
        "research or chase someone.\n"
        "Then one closing line, unlabelled, naming the single thing you would do first.\n"
        "  IT CANNOT BE TELLING THEM SOMETHING. You are talking to them right now - this "
        "briefing IS that. 'I'll send you the pending approvals', 'I'll message you the "
        "list', 'I'll remind you later' all name a step that is already finished by the "
        "time they read it, and they land as an assistant promising to do the one thing it "
        "has just done. Name a concrete recommended next step, clearly as a recommendation "
        "unless the data proves it is underway. If the honest answer is that everything waits on them, "
        "say that instead - 'nothing moves until the competitor names land' is a true "
        "closing line and a useful one.\n\n"
        "Skip any part you have nothing real for. An empty heading is worse than no "
        "heading - it teaches them the structure is decoration and the whole thing gets "
        "skimmed from the third day on.\n\n"
        "YOU ARE WRITING TO THEM, NOT ABOUT THEM. Address them as 'you'. A line telling "
        "somebody else to contact the founder - 'send a quick Slack to the founder asking "
        "for X' - is addressed to a colleague and delivered to its own subject.\n\n"
        "PLAIN WORDS. Consultant vocabulary - go-to-market motion, linchpin, "
        "differentiated narrative, acquisition targets, alignment - describes work without "
        "saying anything about it. Name the actual thing: which page, which customer, which "
        "number, what changed. If a sentence would survive being pasted into another "
        "company's briefing unedited, it is telling this founder nothing.\n\n"
        "Voice: warm, direct, senior. Short lines, one idea each - a dash in front of each "
        "item under a heading. No 'Subject:', no sign-off, no emoji."
    )

    def _llm_briefing(self, structured: str, *, prior: str = "") -> str | None:
        if not structured.strip():
            return None
        try:
            # Same primary model the live chat uses - the briefing is a flagship
            # surface and was previously written by the smallest model in the stack.
            from app.agents.ceo.agent import _llm_call, _use_primary_provider
            user = f"Today's state:\n{structured}\n\n"
            if prior:
                user += (
                    "YESTERDAY'S BRIEFING (already sent):\n"
                    f"{prior}\n\n"
                    "Do NOT rewrite the same morning. Lead with what changed or got worse "
                    "since yesterday. If the state is essentially unchanged, say that in "
                    "one short line under *At risk* or *Today* and do not repeat the same "
                    "overdue/stale list in the same words. Write the briefing.\n"
                )
            else:
                user += "Write the briefing.\n"
            resp = _llm_call(
                _use_primary_provider(),
                grok_fast=True,
                messages=[
                    {"role": "system", "content": self._BRIEFING_SYSTEM},
                    {"role": "user", "content": user},
                ],
                temperature=0.55,
                # Raised with the labelled parts. At 450 a briefing that opens with a
                # schedule and three headings runs out of budget mid-list, and a truncated
                # digest ends without the part that says what needs the founder - which is
                # the one part the subject line and the app both read.
                max_tokens=900,
            )
            text = (resp.choices[0].message.content or "").strip()
            return text or None
        except Exception as e:
            log.warning(f"Briefing LLM compose failed, using template: {e}")
            return None

    def _template_briefing(self, data: dict) -> str:
        """Deterministic fallback when the LLM is unavailable. Same voice, no invention."""
        lines: list[str] = ["Here's where things stand today."]

        behind = [
            o for o in (data.get("okrs") or [])
            if isinstance(o.get("progress"), int) and o["progress"] < 50
        ]
        if behind:
            o = behind[0]
            lines.append(
                f"On goals: \"{o.get('title')}\" is at {o.get('progress', 0)}%"
                + (f" for {o.get('timeframe')}" if o.get("timeframe") else "")
                + " - worth a look at whether this week's work is actually moving it."
            )

        if data["overdue"]:
            lines.append(f"{len(data['overdue'])} item(s) are overdue - start here:")
            for t in data["overdue"][:3]:
                lines.append(f"  - {t.get('title')} ({t.get('days_overdue', 0)}d overdue)")
        if data["pending_approvals"]:
            lines.append(
                f"{data['pending_approvals']} approval(s) are blocked waiting on you - "
                "nothing ships until you clear them."
            )
        if data["open_tasks"] and not data["overdue"] and not data["pending_approvals"]:
            lines.append(f"{data['open_tasks']} task(s) are in progress across your teams.")
        if data["commitments"]:
            lines.append(f"Still open from earlier ({len(data['commitments'])}):")
            for c in data["commitments"][:3]:
                lines.append(f"  - {c.get('description')}")
        if data["stale"]:
            lines.append(
                f"{len(data['stale'])} task(s) haven't moved in a while - "
                "worth deciding whether they're still real."
            )

        if len(lines) == 1:
            lines.append("Marketing work and blockers are listed below." if (data.get('team') or {}).get('marketing_evidence')
                         else "Nothing urgent, nothing overdue - a good day to work on the goals rather than the inbox.")
        elif data["overdue"]:
            lines.append("I'd clear the overdue items first, then the approvals.")
        elif data["pending_approvals"]:
            lines.append("I'd clear the approvals first - they're blocking other people's work.")
        return "\n".join(lines)
