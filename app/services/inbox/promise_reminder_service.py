"""
"Due tomorrow - the draft is ready": one nudge per promise, before it is late.

Preparing a promise's work is only half of keeping it. The prepared document arrives the
moment it is ready, which can be days before the due date, and by Friday it is one message
among many. This says, once, the day before (or on the day, for a promise found too late
for that): what is due, to whom, and exactly where it stands - ready to send with one
approval, prepared but not sent, still being prepared, or not started.

ONE MESSAGE PER WORKSPACE PER PASS, NOT ONE PER PROMISE. Three promises due tomorrow are
one thing to deal with, and three pings are three interruptions.

ONCE PER DUE DATE. `commitments.reminded_for` (migration 122) records the due date a
reminder went out for, so the same deadline is never repeated, and a deadline that moves
is reminded again. It is marked only after a channel accepted the message.

WAKING HOURS ONLY, IN THE COMPANY'S OWN CLOCK. "Tomorrow" turns true at midnight; a
reminder at 00:30 is noise. It waits for the working day instead.
"""

from __future__ import annotations

from datetime import date, timedelta

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: The local hours a reminder may go out in: from the start of the working day until the
#: evening. Outside them it waits; the heartbeat comes back every half hour.
FIRST_HOUR, LAST_HOUR = 9, 20


class PromiseReminder:

    def sweep(self) -> dict:
        from app.services.inbox.sent_commitment_service import consenting_companies
        totals = {"companies": 0, "reminded": 0}
        for company_id in consenting_companies():
            try:
                n = self.run(company_id)
            except Exception as e:
                log.warning(f"promise reminders failed for {company_id[:8]}: {e}")
                continue
            if n:
                totals["companies"] += 1
                totals["reminded"] += n
        return totals

    def run(self, company_id: str, *, company: dict | None = None) -> int:
        """Remind about promises due today or tomorrow. Returns how many were included."""
        from app.services.company.company_clock import local_now
        now = local_now(company_id, company=company)
        if not FIRST_HOUR <= now.hour < LAST_HOUR:
            return 0
        today = now.date()
        due = self.due_soon(company_id, today)
        if not due:
            return 0

        company = company or self._company(company_id)
        if not company:
            return 0
        states = self._work_states(company_id, [p["id"] for p in due])
        body = self.message(due, states, today)

        from app.services.social.digest_delivery import deliver, titled
        heading = (f"{len(due)} promises due soon" if len(due) > 1
                   else f"Due {self._when(due[0]['due_date'], today)}: {due[0]['description']}")
        sent = deliver(company_id, company, body, header="",
                       subject=titled(company, heading[:120]), kind="promise_reminder",
                       subject_id=f"{today.isoformat()}:{','.join(p['id'] for p in due)}"[:200],
                       chat_title=heading[:120], broadcast=False)
        if not any(sent.get(k) for k in ("chat", "in_app", "email", "whatsapp")):
            # Not marked: the next pass tries again rather than the reminder being lost.
            log.warning(f"promise reminder for {company_id[:8]} reached no channel")
            return 0
        for p in due:
            (supabase.table("commitments").update({"reminded_for": p["due_date"]})
             .eq("company_id", company_id).eq("id", p["id"]).execute())
        return len(due)

    @staticmethod
    def due_soon(company_id: str, today: date) -> list[dict]:
        """Open promises from sent mail due today or tomorrow, not yet reminded for that date."""
        tomorrow = (today + timedelta(days=1)).isoformat()
        rows = (supabase.table("commitments")
                .select("id,description,due_date,counterparty,counterparty_name,reminded_for")
                .eq("company_id", company_id).eq("origin", "sent_email").eq("status", "open")
                .gte("due_date", today.isoformat()).lte("due_date", tomorrow)
                .order("due_date", desc=False).limit(20).execute().data or [])
        return [r for r in rows if r.get("reminded_for") != r.get("due_date")]

    @staticmethod
    def _work_states(company_id: str, ids: list[str]) -> dict[str, dict]:
        """Each promise's prepared work and send approval, keyed by commitment id."""
        if not ids:
            return {}
        keys = [f"commitment:{i}" for i in ids]
        jobs = (supabase.table("proactive_work")
                .select("source_key,status,title,approval_id")
                .eq("company_id", company_id).in_("source_key", keys).execute().data or [])
        approval_ids = [j["approval_id"] for j in jobs if j.get("approval_id")]
        approvals = {}
        if approval_ids:
            approvals = {a["id"]: a.get("status") for a in (
                supabase.table("approvals").select("id,status")
                .eq("company_id", company_id).in_("id", approval_ids).execute().data or [])}
        out = {}
        for job in jobs:
            cid = str(job["source_key"]).split(":", 1)[1]
            out[cid] = {**job, "approval_status": approvals.get(job.get("approval_id"))}
        return out

    @classmethod
    def message(cls, due: list[dict], states: dict[str, dict], today: date) -> str:
        lines = ["*Promises due soon*"]
        for p in due:
            who = p.get("counterparty_name") or p.get("counterparty") or "them"
            lines += ["", f"*{cls._when(p['due_date'], today).capitalize()}* - "
                          f"{p['description']} (to {who})",
                      f"  {cls._status(states.get(p['id']))}"]
        lines += ["", "Mark one done or drop it from Alex → Promises you made."]
        return "\n".join(lines)

    @staticmethod
    def _status(state: dict | None) -> str:
        """Where the work stands, in the terms the founder acts on."""
        if not state:
            return "Not prepared yet - ask Alex in chat if you want a draft."
        if state.get("approval_status") == "pending":
            return "Draft ready - approve it and it sends from your mailbox."
        if state.get("approval_status") == "approved":
            return "Approved - check it went out."
        status = state.get("status")
        if status == "delivered":
            return f"Prepared: {state.get('title') or 'in Documents'} - send it yourself."
        if status in ("pending", "researching", "ready", "delivering"):
            return "Alex is preparing it now."
        return "Alex could not prepare this one - it needs you."

    @staticmethod
    def _when(due_date: str, today: date) -> str:
        return "today" if due_date == today.isoformat() else "tomorrow"

    @staticmethod
    def _company(company_id: str) -> dict | None:
        from app.repositories.company_repository import CompanyRepository
        return CompanyRepository().get_by_id(company_id)
