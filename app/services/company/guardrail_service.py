"""
Company guardrails - spend caps, workflow runtime limits, failure budgets.

Campaign-level metrics guardrails live in CampaignGuardian (per-campaign JSON).
This module applies org-wide policy before workflows and paid actions run.
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta

from app.repositories.company_repository import CompanyRepository
from app.repositories.audit_repository import AuditRepository
from app.core.logger import get_logger
from app.utils.money import parse_inr

log = get_logger(__name__)

DEFAULT_GUARDRAILS: dict = {
    # What THIS account may post, where the platform's answer depends on the account.
    # 280 is X's free limit; a Premium account writes far more, and hardcoding the free
    # number turned a fact about the platform into a rule we imposed. None means "use the
    # built-in default for that platform".
    "post_char_limit_twitter": None,
    "post_char_limit_linkedin": None,
    "max_workflow_runtime_minutes": 180,
    "max_workflow_step_failures": 3,
    "max_paid_spend_inr": None,
    "max_daily_paid_spend_inr": None,
    "max_daily_agent_failures": 25,
    "monitoring_enabled": True,
    "alert_stale_approval_hours": 48,
    # How long a human's workflow task may sit past its deadline before an AI
    # teammate covers it so the workflow can move. Set to None to never cover -
    # then the run waits for that person however long it takes.
    "cover_human_task_after_hours": 48,
    # Hiring ATS: strict=True means every must-have required (default).
    # Set strict=False and ats_minimum_must_match=80 for flexible companies
    # (80% of must-haves is enough to pass the hard gate).
    "ats_strict": True,
    "ats_minimum_must_match": 100,
    # May MarketingTick publish organic social copy without a person seeing it first?
    #
    # ON by default, deliberately, and not because the risk is zero - because the alternative
    # shape is worse. As an off-by-default switch it needs a settings toggle, and a founder
    # meets that toggle on their first day, before this system has written anything, which is
    # the worst possible moment to decide whether to trust it. So the product would be asking
    # a question nobody can answer yet, on a settings page that already has too many.
    #
    # What makes the default defensible is that it is not the only gate. Four others still
    # hold, and each one independently: the FIRST post on any newly connected channel waits
    # for a person (MarketingTick._has_published_before), copy must clear the calibrated
    # quality floor (ContentCritic.PUBLISH_FLOOR), unsourced claims and fabricated proof are
    # refused outright, and paid spend never goes unattended at all. What this flag actually
    # permits is the narrow case of a proven channel plus copy that already passed judgement.
    #
    # Worth knowing when revisiting: of the 28 approvals ever decided in this product, 8 were
    # approved - a 29% rate - and no social_post had been decided at all. That is the argument
    # for earned autonomy per channel (N clean approvals before a channel goes unattended,
    # any rejection resets it) rather than one global boolean. This is the pragmatic default
    # until that exists, not the end state.
    #
    # Registered here because save_guardrails whitelists against these keys - a flag missing
    # from this dict is silently dropped by PATCH /company/guardrails, so it could be read
    # and never set, and the feature it gates was unreachable through the product.
    "auto_publish_organic": True,
    # How much a department may do on its own, counted per department (department_signals).
    # A director that notices something wakes, decides, and may start work inside its own
    # team; these are the ceiling on how often and how much, so ten departments noticing
    # things cannot become thirty initiatives and a bill. Anything that would send, publish
    # or spend still waits for an approval regardless of these.
    "department_autonomy": {
        "max_wakes_per_day": 4,
        "max_new_initiatives_per_week": 2,
        "max_leads_per_recovery": 10,
        # New companies the weekly review may put in the pipeline. Found, not emailed:
        # how many are written to is max_leads_per_recovery, under Sales delivery policy.
        "max_new_prospects_per_week": 15,
        # Posts Marketing may write in a week on its own. They go to the founder as one
        # approval - this limits how much there is to read, not what is published.
        "max_posts_per_week": 5,
        # Pieces of work a director may hand their team in a week's mission. Each is a
        # step of that week's plan, run on its day; none of them publishes or spends.
        "max_work_items_per_week": 5,
    },
    # An open lead with no activity for this many days is a stalled one (Sales watcher).
    "sales_stale_after_days": 5,
    # A connected channel with nothing published or scheduled for this many days is a
    # quiet one, and finished work waiting this long for approval is a pile (Marketing).
    "marketing_quiet_after_days": 7,
    "marketing_waiting_after_days": 3,
    "sales_delivery": {"enabled": False, "sender_email": None, "max_daily_emails": 10},
}

_FAILURE_ACTIONS = frozenset({
    "workflow_step_failed",
    "workflow_run_failed",
    "workflow_failed",
})


def _parse_inr(value) -> float | None:
    """Back-compat alias — prefer app.utils.money.parse_inr."""
    return parse_inr(value)

class GuardrailService:

    def __init__(self) -> None:
        self._companies = CompanyRepository()
        self._audit = AuditRepository()

    def get_guardrails(self, company_id: str) -> dict:
        row = self._companies.find_one(id=company_id)
        stored = (row or {}).get("guardrails") or {}
        if not isinstance(stored, dict):
            stored = {}
        merged = {**DEFAULT_GUARDRAILS, **stored}
        return merged

    def save_guardrails(self, company_id: str, updates: dict) -> dict:
        from uuid import UUID
        current = self.get_guardrails(company_id)
        allowed_keys = set(DEFAULT_GUARDRAILS.keys())
        for k, v in (updates or {}).items():
            if k in allowed_keys:
                current[k] = v
        self._companies.update(UUID(company_id), {"guardrails": current})
        return current

    def check_workflow_continue(self, company_id: str, run: dict) -> dict:
        """Return {allowed: bool, reason: str}."""
        g = self.get_guardrails(company_id)
        max_min = g.get("max_workflow_runtime_minutes")
        if max_min is not None:
            started = run.get("created_at")
            if started:
                try:
                    if isinstance(started, str):
                        started_dt = datetime.fromisoformat(started.replace("Z", "+00:00"))
                    else:
                        started_dt = started
                    # Time parked at human-approval gates must NOT count toward runtime -
                    # approvals have no timeout (a user may return hours later).
                    wait_sec = self._approval_wait_seconds(run.get("state") or {})
                    elapsed = (
                        (datetime.now(timezone.utc) - started_dt).total_seconds() - wait_sec
                    ) / 60
                    if elapsed > float(max_min):
                        return {
                            "allowed": False,
                            "reason": f"Workflow exceeded max runtime ({max_min} min)",
                            "code": "max_runtime",
                        }
                except Exception:
                    pass

        max_fails = g.get("max_workflow_step_failures")
        if max_fails is not None:
            fails = int((run.get("state") or {}).get("failure_count") or 0)
            if fails >= int(max_fails):
                return {
                    "allowed": False,
                    "reason": f"Workflow failure budget exhausted ({fails}/{max_fails})",
                    "code": "failure_budget",
                }

        daily_cap = g.get("max_daily_agent_failures")
        if daily_cap is not None:
            daily = self._count_daily_failures(company_id)
            if daily >= int(daily_cap):
                return {
                    "allowed": False,
                    "reason": f"Daily agent failure budget reached ({daily}/{daily_cap})",
                    "code": "daily_failure_budget",
                }

        return {"allowed": True, "reason": ""}

    @staticmethod
    def _approval_wait_seconds(state: dict) -> float:
        """Total seconds the run has spent paused at approval gates, including any
        currently in-progress wait. Excluded from runtime so approvals never time out."""
        total = float(state.get("approval_wait_seconds") or 0)
        in_progress = state.get("approval_wait_started_at")
        if in_progress:
            try:
                started = datetime.fromisoformat(str(in_progress).replace("Z", "+00:00"))
                total += max(0.0, (datetime.now(timezone.utc) - started).total_seconds())
            except Exception:
                pass
        return total

    def check_paid_spend(self, company_id: str, budget_value, currency: str | None = None) -> dict:
        """Return {allowed: bool, reason: str, amount_inr: float|None}.

        The caps are rupees. A budget in another currency cannot be compared without an
        exchange rate, so when a cap is set it is refused and said, never waved through.
        """
        amount = _parse_inr(budget_value)
        g = self.get_guardrails(company_id)
        code = (currency or "").strip().upper()
        if code and code != "INR" and (g.get("max_paid_spend_inr") is not None
                                       or g.get("max_daily_paid_spend_inr") is not None):
            return {
                "allowed": False,
                "reason": (f"This budget is in {code} and the company's spend caps are in INR - "
                           "they cannot be compared without an exchange rate. Adjust the caps "
                           "or approve this outside the cap."),
                "amount_inr": None,
            }
        cap = g.get("max_paid_spend_inr")
        if cap is not None and amount is not None and amount > float(cap):
            return {
                "allowed": False,
                "reason": f"Budget ₹{amount:g} exceeds company max paid spend ₹{float(cap):g}",
                "amount_inr": amount,
            }
        daily_cap = g.get("max_daily_paid_spend_inr")
        if daily_cap is not None and amount is not None:
            spent_today = self._sum_daily_approved_spend(company_id)
            if spent_today + amount > float(daily_cap):
                return {
                    "allowed": False,
                    "reason": (
                        f"Daily paid spend cap ₹{float(daily_cap):g} would be exceeded "
                        f"(already ₹{spent_today:g} + ₹{amount:g})"
                    ),
                    "amount_inr": amount,
                }
        return {"allowed": True, "reason": "", "amount_inr": amount}

    def record_workflow_failure(self, company_id: str, run_id: str, reason: str) -> None:
        try:
            from app.services.company.audit_service import AuditService
            AuditService().log(
                company_id,
                "workflow_step_failed",
                reason[:400],
                workflow_run_id=run_id,
                entity_type="workflow_run",
                entity_id=run_id,
            )
        except Exception as e:
            log.warning(f"guardrail audit failed: {e}")

    def _count_daily_failures(self, company_id: str) -> int:
        since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        try:
            res = (
                self._audit._db.table("action_audit_log")
                .select("id", count="exact")
                .eq("company_id", company_id)
                .gte("created_at", since)
                .in_("action_type", list(_FAILURE_ACTIONS))
                .execute()
            )
            return res.count or 0
        except Exception:
            return 0

    def _sum_daily_approved_spend(self, company_id: str) -> float:
        since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        total = 0.0
        try:
            rows = (
                self._audit._db.table("action_audit_log")
                .select("payload")
                .eq("company_id", company_id)
                .eq("action_type", "paid_spend_approved")
                .gte("created_at", since)
                .limit(200)
                .execute()
                .data or []
            )
            for r in rows:
                amt = _parse_inr((r.get("payload") or {}).get("amount_inr"))
                if amt:
                    total += amt
        except Exception:
            pass
        return total

    def log_paid_spend_approved(self, company_id: str, amount_inr: float | None, meta: dict) -> None:
        try:
            from app.services.company.audit_service import AuditService
            AuditService().log(
                company_id,
                "paid_spend_approved",
                f"Paid spend approved: ₹{amount_inr:g}" if amount_inr else "Paid spend approved",
                payload={"amount_inr": amount_inr, **(meta or {})},
                entity_type="approval",
                entity_id=meta.get("approval_id"),
            )
        except Exception:
            pass
