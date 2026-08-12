"""
Briefing Service - Alex's proactive heartbeat.

Compiles a company's current state (overdue tasks, open follow-ups, pending
approvals, stale work) into a short daily briefing written in Alex's voice.
Used by the scheduler (auto, daily) and the manual /briefings/generate endpoint.
"""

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

        # Skip empty briefings on the auto path - nothing worth pinging about.
        if not force and not data["has_content"]:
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
                from app.services.digest_delivery import deliver

                # _gather's company lookup is best-effort and can come back empty; the
                # fan-out needs an owner_id or it silently drops email AND WhatsApp.
                co = dict(data.get("company") or {})
                co.setdefault("owner_id", user_id)
                took = deliver(
                    company_id, co, content,
                    header=":sunrise: *Your Zavorik AI morning briefing*\n\n",
                    subject="Your Zavorik AI morning briefing",
                    kind="daily", want_thread=True, save_in_app=False,
                    chat_title="Morning briefing",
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
                from app.services.company_clock import is_past_local_hour

                if not is_past_local_hour(cid, briefing_hour, company=c):
                    continue
            if self._briefings.exists_today(cid):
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

        has_content = bool(
            overdue or commitments or pending_approvals or stale or open_tasks > 0,
        )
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
            "has_content": has_content,
        }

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
        llm_text = self._llm_briefing(structured) if data["has_content"] else None
        return llm_text or self._template_briefing(data)

    def _structured_summary(self, data: dict) -> str:
        parts: list[str] = []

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
            parts.append(f"PENDING APPROVALS: {data['pending_approvals']}")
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
        "You are Alex, Chief of Staff at this company, writing the founder's morning "
        "briefing. This is the first thing they read today, so it has to be worth the "
        "60 seconds - you are their operator, not a task counter.\n\n"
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
        "Voice: warm, direct, senior. 4-6 short lines. Plain text - no headers, no "
        "'Subject:', no sign-off, no emoji, no bullet symbols beyond a simple dash."
    )

    def _llm_briefing(self, structured: str) -> str | None:
        if not structured.strip():
            return None
        try:
            # Same primary model the live chat uses - the briefing is a flagship
            # surface and was previously written by the smallest model in the stack.
            from app.agents.ceo_agent import _llm_call, _default_use_gemini
            resp = _llm_call(
                _default_use_gemini(),
                grok_fast=True,
                messages=[
                    {"role": "system", "content": self._BRIEFING_SYSTEM},
                    {"role": "user", "content":
                        f"Today's state:\n{structured}\n\nWrite the briefing."},
                ],
                temperature=0.4,
                max_tokens=450,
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
            lines.append("Nothing urgent, nothing overdue - a good day to work on the goals rather than the inbox.")
        elif data["overdue"]:
            lines.append("I'd clear the overdue items first, then the approvals.")
        elif data["pending_approvals"]:
            lines.append("I'd clear the approvals first - they're blocking other people's work.")
        return "\n".join(lines)
