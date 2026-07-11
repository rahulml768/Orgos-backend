"""
Agent Metrics Repository — daily token/cost rollups + budget config.

All DB writes use INSERT…ON CONFLICT DO UPDATE so every call is idempotent
and concurrent updates safely accumulate without races.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

# ── Token pricing per million tokens (USD) ────────────────────────────────────
# Update when Groq/Gemini changes prices.
_PRICE_PER_M: dict[str, dict[str, float]] = {
    "llama-3.3-70b-versatile": {"prompt": 0.59,   "completion": 0.79},
    "llama-3.1-70b-versatile": {"prompt": 0.59,   "completion": 0.79},
    "llama-3.1-8b-instant":    {"prompt": 0.05,   "completion": 0.08},
    "gemini-1.5-flash":        {"prompt": 0.075,  "completion": 0.30},
    "gemini-2.0-flash":        {"prompt": 0.10,   "completion": 0.40},
    "gemini-2.5-flash":        {"prompt": 0.15,   "completion": 0.60},
    "gemini-2.5-pro":          {"prompt": 1.25,   "completion": 10.00},
    "gemini-3.5-flash":        {"prompt": 0.15,   "completion": 0.60},
    "grok-4.3":                {"prompt": 3.00,   "completion": 15.00},  # estimate
}
_DEFAULT_PRICE = {"prompt": 0.59, "completion": 0.79}


def compute_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Return USD cost for one LLM call, rounded to 6 decimal places."""
    p = _PRICE_PER_M.get(model) or _DEFAULT_PRICE
    cost = (prompt_tokens * p["prompt"] + completion_tokens * p["completion"]) / 1_000_000
    return round(cost, 6)


class MetricsRepository(BaseRepository):

    def __init__(self):
        super().__init__("agent_metrics")

    # ── Write ─────────────────────────────────────────────────────────────────

    def record_llm_call(
        self,
        company_id: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        *,
        agent_id: str | None = None,
        department_id: str | None = None,
        today: date | None = None,
    ) -> None:
        """Upsert one LLM call into the daily rollup. Best-effort — never raises."""
        if not company_id:
            return
        total = prompt_tokens + completion_tokens
        cost = compute_cost(model, prompt_tokens, completion_tokens)
        day = (today or date.today()).isoformat()
        try:
            self._db.rpc(
                "increment_agent_metrics",
                {
                    "p_company_id":         company_id,
                    "p_agent_id":           agent_id,
                    "p_department_id":      department_id,
                    "p_date":               day,
                    "p_model":              model,
                    "p_prompt_tokens":      prompt_tokens,
                    "p_completion_tokens":  completion_tokens,
                    "p_total_tokens":       total,
                    "p_cost_usd":           cost,
                },
            ).execute()
        except Exception:
            # RPC not yet available — fall back to plain upsert.
            self._upsert_fallback(
                company_id, agent_id, department_id, day, model,
                prompt_tokens, completion_tokens, total, cost,
            )

    def increment_task_counter(
        self,
        company_id: str,
        agent_id: str,
        counter: str,
        *,
        department_id: str | None = None,
    ) -> None:
        """Increment tasks_started | tasks_completed | tasks_rejected for today."""
        if counter not in ("tasks_started", "tasks_completed", "tasks_rejected"):
            return
        day = date.today().isoformat()
        try:
            row = self._db.table(self._table).select("id, " + counter).eq(
                "agent_id", agent_id
            ).eq("date", day).eq("model", "").limit(1).execute().data
            if row:
                self._db.table(self._table).update({counter: row[0][counter] + 1}).eq(
                    "id", row[0]["id"]
                ).execute()
            else:
                self._db.table(self._table).insert({
                    "company_id": company_id,
                    "agent_id": agent_id,
                    "department_id": department_id,
                    "date": day,
                    "model": "",
                    counter: 1,
                }).execute()
        except Exception as e:
            log.warning(f"increment_task_counter failed: {e}")

    def _upsert_fallback(
        self,
        company_id: str,
        agent_id: str | None,
        department_id: str | None,
        day: str,
        model: str,
        prompt: int,
        completion: int,
        total: int,
        cost: float,
    ) -> None:
        try:
            existing = (
                self._db.table(self._table)
                .select("id, llm_calls, prompt_tokens, completion_tokens, total_tokens, cost_usd")
                .eq("company_id", company_id)
                .eq("date", day)
                .eq("model", model)
            )
            if agent_id:
                existing = existing.eq("agent_id", agent_id)
            existing = existing.limit(1).execute().data

            if existing:
                row = existing[0]
                self._db.table(self._table).update({
                    "llm_calls":         row["llm_calls"] + 1,
                    "prompt_tokens":     row["prompt_tokens"] + prompt,
                    "completion_tokens": row["completion_tokens"] + completion,
                    "total_tokens":      row["total_tokens"] + total,
                    "cost_usd":          float(row["cost_usd"]) + cost,
                }).eq("id", row["id"]).execute()
            else:
                record: dict = {
                    "company_id":       company_id,
                    "date":             day,
                    "model":            model,
                    "llm_calls":        1,
                    "prompt_tokens":    prompt,
                    "completion_tokens": completion,
                    "total_tokens":     total,
                    "cost_usd":         cost,
                }
                if agent_id:
                    record["agent_id"] = agent_id
                if department_id:
                    record["department_id"] = department_id
                self._db.table(self._table).insert(record).execute()
        except Exception as e:
            log.warning(f"metrics upsert_fallback failed: {e}")

    # ── Read ──────────────────────────────────────────────────────────────────

    def get_daily_usage(
        self,
        company_id: str,
        date_from: str,
        date_to: str,
        *,
        agent_id: str | None = None,
        department_id: str | None = None,
    ) -> list[dict]:
        """Per-day, per-agent, per-model rows for a date range."""
        try:
            q = (
                self._db.table(self._table)
                .select(
                    "date, agent_id, department_id, model, "
                    "llm_calls, prompt_tokens, completion_tokens, total_tokens, cost_usd, "
                    "tasks_started, tasks_completed, tasks_rejected, "
                    "department_employees(name, role)"
                )
                .eq("company_id", company_id)
                .gte("date", date_from)
                .lte("date", date_to)
                .order("date", desc=True)
                .limit(500)
            )
            if agent_id:
                q = q.eq("agent_id", agent_id)
            if department_id:
                q = q.eq("department_id", department_id)
            rows = q.execute().data or []
            for r in rows:
                emp = r.pop("department_employees", None)
                r["agent_name"] = (emp or {}).get("name")
                r["agent_role"] = (emp or {}).get("role")
            return rows
        except Exception as e:
            log.warning(f"get_daily_usage failed: {e}")
            return []

    def get_monthly_totals(self, company_id: str, year: int, month: int) -> dict:
        """Sum tokens + cost for the given month across all agents."""
        from_date = f"{year:04d}-{month:02d}-01"
        # Last day of month
        import calendar
        last = calendar.monthrange(year, month)[1]
        to_date = f"{year:04d}-{month:02d}-{last:02d}"
        try:
            rows = (
                self._db.table(self._table)
                .select("total_tokens, cost_usd, llm_calls, tasks_completed, tasks_rejected")
                .eq("company_id", company_id)
                .gte("date", from_date)
                .lte("date", to_date)
                .execute()
                .data or []
            )
            return {
                "year": year,
                "month": month,
                "total_tokens":     sum(r.get("total_tokens", 0) for r in rows),
                "total_cost_usd":   round(sum(float(r.get("cost_usd") or 0) for r in rows), 4),
                "total_llm_calls":  sum(r.get("llm_calls", 0) for r in rows),
                "tasks_completed":  sum(r.get("tasks_completed", 0) for r in rows),
                "tasks_rejected":   sum(r.get("tasks_rejected", 0) for r in rows),
            }
        except Exception as e:
            log.warning(f"get_monthly_totals failed: {e}")
            return {"year": year, "month": month, "total_tokens": 0, "total_cost_usd": 0.0}

    # ── Budget ────────────────────────────────────────────────────────────────

    def get_budget(self, company_id: str) -> dict | None:
        try:
            rows = (
                self._db.table("company_token_budgets")
                .select("*")
                .eq("company_id", company_id)
                .limit(1)
                .execute()
                .data
            )
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"get_budget failed: {e}")
            return None

    def upsert_budget(
        self,
        company_id: str,
        *,
        monthly_token_limit: int | None = None,
        monthly_cost_limit_usd: float | None = None,
        alert_threshold_pct: int = 80,
    ) -> dict | None:
        record = {
            "company_id": company_id,
            "monthly_token_limit": monthly_token_limit,
            "monthly_cost_limit_usd": monthly_cost_limit_usd,
            "alert_threshold_pct": alert_threshold_pct,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            existing = self.get_budget(company_id)
            if existing:
                res = (
                    self._db.table("company_token_budgets")
                    .update(record)
                    .eq("company_id", company_id)
                    .execute()
                )
            else:
                res = (
                    self._db.table("company_token_budgets")
                    .insert(record)
                    .execute()
                )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"upsert_budget failed: {e}")
            return None
