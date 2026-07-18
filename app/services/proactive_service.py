"""
Proactive Alex — the daily self-initiated review.

Everything else in the product waits to be asked. This does not: once a day, on the
heartbeat, Alex looks at the company's real state on his own and decides what a chief of
staff who owns the outcome would DO or RAISE today — then does the safe, reversible things
himself and posts a short digest of what he did and what still needs the founder.

Two hard rules make this safe rather than noisy or dangerous:

  Capability boundary — the pass runs with a RESTRICTED toolset (read / research / internal
  record only). It physically cannot publish, spend, send or approve, no matter what the
  model decides. That's a security scope, not a prompt request.

  Grounded and rare — Alex acts only on real signals already in the data, never invents a
  reason to act, and "nothing needs attention today" is a correct, common outcome that
  produces no post. Proactivity that pings for its own sake is worse than silence.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

# Read / research / internal-record tools only. Anything that leaves the company or costs
# money or publishes (delegate, propose_workflow, prepare_tool_action, review_approval,
# start_workflow, present_visually, …) is deliberately absent — the unsupervised pass must
# not be able to reach for them.
SAFE_TOOLS = {
    # look
    "get_tasks", "get_approvals", "get_okrs", "get_commitments",
    "task_overview", "team_standup",
    "search_memory", "recall_decisions", "recall_timeline", "graph_lookup",
    "analytics_report", "search_console_report", "measure_goal", "scan_opportunities",
    # research (read-only external)
    "web_search", "deep_research", "analyze_competitor",
    # internal record / follow-up (all reversible, nothing leaves the company)
    "create_task", "update_task_status", "track_commitment", "resolve_commitment",
    "record_decision", "record_observation", "update_key_result", "remember_preference",
    "growth_insight", "forecast",
}

_REVIEW_PROMPT = (
    "[PROACTIVE REVIEW — no one asked you anything. You are Alex doing your own check-in on "
    "the company, the way a chief of staff who owns the outcome would first thing in the "
    "day.]\n\n"
    "Look at the real state — use your read tools to see what's actually going on: overdue "
    "or stalled tasks and who owns them, goals (OKRs) that are drifting, follow-ups you "
    "committed to, anything you've been tracking that may have moved. Then decide what "
    "GENUINELY deserves action or the founder's attention TODAY.\n\n"
    "For any goal that is a measurable metric (traffic, revenue, leads, rankings, signups), "
    "call measure_goal to pull its REAL current value from whatever source is connected and "
    "update its progress — don't eyeball it. Then judge it against the target and the "
    "timeframe: if it's behind the pace it needs, that is exactly the kind of thing to raise, "
    "with the concrete moves that would close the gap. If nothing connected can measure it, "
    "note that rather than guessing a number.\n\n"
    "Also look OUTWARD, not just at problems: call scan_opportunities to see what has moved "
    "lately — competitor/industry news, changes you've tracked, our own site's health — and "
    "judge whether there's a genuine opportunity to seize or a risk emerging. Surface only the "
    "real ones, each tied to its signal, with the concrete move and an offer to set it up. A "
    "quiet day with nothing worth jumping on is a fine answer.\n\n"
    "For each real thing you find:\n"
    "- If it's a SAFE, reversible, internal move — research a change, record a decision or "
    "an observation, create or reassign an internal task, update a goal's progress, log a "
    "follow-up — just DO it now with your tools.\n"
    "- If it would go OUTSIDE the company, cost money, publish, send, or approve something — "
    "you must NOT do it here (you don't have those tools right now, on purpose). Note it as "
    "something that needs the founder, so they can green-light it.\n\n"
    "GROUND EVERYTHING in the real signals. Never invent a reason to act, never manufacture "
    "a pattern from thin evidence, and do not act on something you already handled. Most "
    "days the honest answer is that little or nothing needs attention — if so, say exactly "
    "that.\n\n"
    "End with a SHORT digest, in your own voice, two labelled parts and nothing else:\n"
    "• *Did* — what you actually did just now (only real tool results; omit if none).\n"
    "• *Needs you* — the few things that need the founder, each with the one decision you're "
    "asking for (omit if none).\n"
    "If there is genuinely nothing worth either, reply with exactly: NOTHING_TO_REPORT"
)


_WEEKLY_PROMPT = (
    "[WEEKLY REVIEW — no one asked. It's the end of the week and you, as chief of staff, are "
    "writing the review the founder reads to know where the company stands and what matters "
    "next week. Pull the real picture with your tools before you write; do not eyeball it.]\n\n"
    "Gather the real picture first: task_overview and get_okrs for where things stand, "
    "measure_goal on each metric goal to get its REAL current value and pace, team_standup to "
    "hear what each department actually did, scan_opportunities for what's moved outside and "
    "any emerging risk. Use what comes back — never fill a gap with a guess.\n\n"
    "Then write the review as a clear, skimmable brief with EXACTLY these sections (use a "
    "bold heading for each; drop a section only if it is genuinely empty):\n"
    "*1. Company summary* — 2-3 lines: the real state of the business this week — momentum, "
    "where goals actually stand (cite the measured numbers), the single most important thing.\n"
    "*2. Department reports* — one tight line per active team on what they did / where they "
    "are, from the standup. Only teams that exist.\n"
    "*3. Risks* — real risks surfacing now (a goal off pace, a stalled thread, something from "
    "the scan). Each with why it matters. Omit if genuinely none.\n"
    "*4. Opportunities* — real openings worth taking, each tied to its signal and the move it "
    "implies. Omit if none.\n"
    "*5. Next week's priorities* — the 3-5 things that should actually get done next week, in "
    "priority order, each concrete and owned. This is the part the founder acts on.\n\n"
    "Keep it tight and real — a founder skims this. Every number must come from a tool this "
    "run; every claim from the real data. No filler, no invented metrics, no placeholders."
)


class ProactiveService:

    def __init__(self) -> None:
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.memory_repository import MemoryRepository
        from app.repositories.briefing_repository import BriefingRepository
        self._companies = CompanyRepository()
        self._memory = MemoryRepository()
        self._briefings = BriefingRepository()

    # ── Entry points ───────────────────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        totals = {"ran": 0, "posted": 0, "skipped": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"proactive: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid or not self._enabled(cid):
                continue
            try:
                r = self.run_for_company(cid, company=c)
                totals["ran"] += 1
                totals["posted"] += 1 if r.get("posted") else 0
                totals["skipped"] += 1 if r.get("skipped") else 0
            except Exception as e:
                log.warning(f"proactive run failed for {cid}: {e}")
        return totals

    def run_for_company(self, company_id: str, *, company: dict | None = None,
                        force: bool = False) -> dict:
        if not force and self._already_ran_today(company_id):
            return {"skipped": True, "reason": "already ran today"}
        company = company or self._companies.find_one(id=company_id)
        if not company:
            return {"skipped": True, "reason": "no company"}

        digest, actions = self._review(company)
        # Record the run regardless, so a restart doesn't re-trigger it the same day.
        self._mark_ran(company_id)

        clean = (digest or "").strip()
        if not clean or "NOTHING_TO_REPORT" in clean.upper():
            log.info(f"proactive[{company_id[:8]}]: nothing to report ({len(actions)} tool calls)")
            return {"posted": False, "skipped": False, "did_nothing": True}

        self._deliver(company_id, company, clean)
        log.info(f"proactive[{company_id[:8]}]: posted digest ({len(actions)} tool calls)")
        return {"posted": True, "digest": clean}

    # ── Core ───────────────────────────────────────────────────────────────────

    def _review(self, company: dict, prompt: str = _REVIEW_PROMPT,
                *, max_iterations: int | None = None) -> tuple[str, list]:
        from app.agents.ceo_agent import CeoAgent
        agent = CeoAgent(company["id"])
        # The capability boundary: this run can only see safe tools.
        agent._tools_override = SAFE_TOOLS
        # A comprehensive pass (weekly review) gathers several signals before writing,
        # so it needs more tool rounds than a normal turn.
        if max_iterations:
            agent._max_iterations_override = max_iterations
        try:
            reply, actions = agent.run(company, history=[], user_message=prompt)
            return reply or "", actions or []
        except Exception as e:
            log.warning(f"proactive review failed: {e}")
            return "", []

    def _deliver(self, company_id: str, company: dict, digest: str,
                 header: str = ":sunrise: *OrgOS — proactive check-in*\n\n",
                 *, subject: str = "OrgOS — your proactive check-in") -> None:
        # Slack (bot token → the team channel), if linked.
        try:
            from app.services.slack_service import notify
            from app.core.config import SLACK_BRIEFING_CHANNEL
            notify(company_id, header + digest, channel=SLACK_BRIEFING_CHANNEL)
        except Exception as e:
            log.debug(f"proactive slack deliver skipped: {e}")
        # In-app briefing for the owner.
        owner = company.get("owner_id")
        try:
            if owner:
                self._briefings.save(company_id, owner, digest, approvals_count=0, tasks_count=0)
        except Exception as e:
            log.debug(f"proactive briefing save skipped: {e}")
        # Email the founder too — the reliable channel when they aren't in Slack.
        if owner:
            self._email_owner(owner, subject, digest)

    def _email_owner(self, owner_id: str, subject: str, digest: str) -> None:
        try:
            rows = (self._companies._db.table("users_profile")
                    .select("email").eq("id", owner_id).limit(1).execute().data or [])
            email = (rows[0].get("email") if rows else "") or ""
            if not email:
                return
            import asyncio
            from app.core.email import send_digest_email
            asyncio.run(send_digest_email(email, subject, digest))
        except Exception as e:
            log.debug(f"proactive owner email skipped: {e}")

    # ── Weekly review (autonomous Friday meeting) ──────────────────────────────

    def run_weekly_for_all_companies(self) -> dict:
        totals = {"ran": 0, "posted": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"weekly: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid or not self._enabled(cid):
                continue
            try:
                r = self.run_weekly_for_company(cid, company=c)
                totals["ran"] += 1
                totals["posted"] += 1 if r.get("posted") else 0
            except Exception as e:
                log.warning(f"weekly run failed for {cid}: {e}")
        return totals

    def run_weekly_for_company(self, company_id: str, *, company: dict | None = None,
                               force: bool = False) -> dict:
        if not force and self._already_ran_this_week(company_id):
            return {"skipped": True, "reason": "already ran this week"}
        company = company or self._companies.find_one(id=company_id)
        if not company:
            return {"skipped": True, "reason": "no company"}

        # Reflect first — synthesise fresh cross-memory insights so the review (and every
        # reply after) draws on the bigger picture, not just this week's rows.
        try:
            from app.services.reflection_service import ReflectionService
            ReflectionService().reflect(company_id)
            from app.agents.ceo_agent import _invalidate_snapshot
            _invalidate_snapshot(company_id)
        except Exception as e:
            log.debug(f"weekly reflection skipped: {e}")

        digest, actions = self._review(company, _WEEKLY_PROMPT, max_iterations=9)
        self._mark_ran_week(company_id)
        clean = (digest or "").strip()
        if not clean:
            return {"posted": False, "did_nothing": True}
        self._deliver(company_id, company, clean,
                      header=":calendar_spiral: *OrgOS — Weekly Review*\n\n",
                      subject="OrgOS — your Weekly Review")
        log.info(f"weekly[{company_id[:8]}]: posted review ({len(actions)} tool calls)")
        return {"posted": True, "digest": clean}

    # ── Guards / dedupe ────────────────────────────────────────────────────────

    def _enabled(self, company_id: str) -> bool:
        """Respect the same monitoring opt-out the heartbeat already honours."""
        try:
            from app.services.guardrail_service import GuardrailService
            g = GuardrailService().get_guardrails(company_id)
            return bool(g.get("monitoring_enabled", True))
        except Exception:
            return True

    def _today(self) -> str:
        return datetime.now(timezone.utc).date().isoformat()

    def _already_ran_today(self, company_id: str) -> bool:
        try:
            rows = self._memory.get_by_type(company_id, "proactive_run", limit=1)
            return bool(rows) and (rows[0].get("content") or "").strip() == self._today()
        except Exception:
            return False

    def _mark_ran(self, company_id: str) -> None:
        try:
            self._memory.save(company_id, "proactive_run", title=None,
                              content=self._today(), source="proactive")
        except Exception as e:
            log.debug(f"proactive mark_ran skipped: {e}")

    def _this_week(self) -> str:
        y, w, _ = datetime.now(timezone.utc).isocalendar()
        return f"{y}-W{w:02d}"

    def _already_ran_this_week(self, company_id: str) -> bool:
        try:
            rows = self._memory.get_by_type(company_id, "weekly_review_run", limit=1)
            return bool(rows) and (rows[0].get("content") or "").strip() == self._this_week()
        except Exception:
            return False

    def _mark_ran_week(self, company_id: str) -> None:
        try:
            self._memory.save(company_id, "weekly_review_run", title=None,
                              content=self._this_week(), source="proactive")
        except Exception as e:
            log.debug(f"weekly mark_ran skipped: {e}")
