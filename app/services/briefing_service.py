"""
Briefing Service — Alex's proactive heartbeat.

Compiles a company's current state (overdue tasks, open follow-ups, pending
approvals, stale work) into a short daily briefing written in Alex's voice.
Used by the scheduler (auto, daily) and the manual /briefings/generate endpoint.
"""

from app.repositories.briefing_repository import BriefingRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.commitment_repository import CommitmentRepository
from app.repositories.approval_repository import ApprovalRepository
from app.repositories.company_repository import CompanyRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class BriefingService:

    def __init__(self):
        self._briefings = BriefingRepository()
        self._tasks = TaskRepository()
        self._commitments = CommitmentRepository()
        self._approvals = ApprovalRepository()
        self._companies = CompanyRepository()

    # ── Public API ────────────────────────────────────────────────────────────

    def get_latest(self, company_id: str) -> dict | None:
        briefing = self._briefings.get_latest(company_id)
        if briefing:
            self._briefings.mark_opened(briefing["id"])
        return briefing

    def generate(self, company_id: str, user_id: str, force: bool = False) -> dict | None:
        """Build + persist a briefing. Returns the saved row (or None on failure)."""
        data = self._gather(company_id)

        # Skip empty briefings on the auto path — nothing worth pinging about.
        if not force and not data["has_content"]:
            return None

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
        return saved

    def generate_for_all_companies(self) -> int:
        """Scheduler entry point — one briefing per company that hasn't had one today."""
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
            "has_content": has_content,
        }

    def _compose(self, company_id: str, data: dict) -> str:
        """Write the briefing. Try Alex's LLM voice; fall back to a clean template."""
        structured = self._structured_summary(data)
        llm_text = self._llm_briefing(structured)
        return llm_text or self._template_briefing(data)

    def _structured_summary(self, data: dict) -> str:
        parts: list[str] = []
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
        return "\n".join(parts)

    def _llm_briefing(self, structured: str) -> str | None:
        if not structured.strip():
            return None
        try:
            from app.core.groq_client import get_groq
            resp = get_groq().chat.completions.create(
                model="llama-3.1-8b-instant",
                messages=[
                    {"role": "system", "content":
                        "You are Alex, the company's AI Chief of Staff, writing a short "
                        "morning briefing. Be direct and action-oriented. 3-5 short lines "
                        "max. Lead with what needs attention now (overdue first). End with "
                        "one suggested next action. No fluff, no greeting headers like "
                        "'Subject:'. Plain text."},
                    {"role": "user", "content":
                        f"Today's state:\n{structured}\n\nWrite the briefing."},
                ],
                temperature=0.4,
                max_tokens=250,
            )
            text = (resp.choices[0].message.content or "").strip()
            return text or None
        except Exception as e:
            log.warning(f"Briefing LLM compose failed, using template: {e}")
            return None

    def _template_briefing(self, data: dict) -> str:
        lines: list[str] = ["Here's where things stand today:"]
        if data["overdue"]:
            lines.append(f"🔴 {len(data['overdue'])} overdue task(s) — these need attention first.")
            for t in data["overdue"][:3]:
                lines.append(f"   • {t.get('title')} ({t.get('days_overdue', 0)}d overdue)")
        if data["pending_approvals"]:
            lines.append(f"📋 {data['pending_approvals']} approval(s) waiting on you.")
        if data["open_tasks"] and not data["overdue"] and not data["pending_approvals"]:
            lines.append(f"📌 {data['open_tasks']} task(s) in progress across your teams.")
        if data["commitments"]:
            lines.append(f"🔔 {len(data['commitments'])} open follow-up(s):")
            for c in data["commitments"][:3]:
                lines.append(f"   • {c.get('description')}")
        if data["stale"]:
            lines.append(f"🟡 {len(data['stale'])} task(s) sitting idle for a while.")
        if len(lines) == 1:
            lines.append("Nothing urgent — you're all clear. Good time to plan ahead.")
        else:
            lines.append("Suggested: clear the overdue items first, then the approvals.")
        return "\n".join(lines)
