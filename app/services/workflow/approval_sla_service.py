"""The approval queue is where this product's work goes to die, and nothing chased it.

The observed failure, in production: five `social_post` approvals - "Publish linkedin post:
Feature Launch", the same post for instagram and twitter, a Studio launch - sat pending from
15 July. Two `workflow_gate` approvals for campaign spend sat from 10 July. Twenty-seven
pending in total, the oldest a month old.

None of that is a code failure. The content was written, the approval was raised, the Slack
card went up once at creation - and then nothing ever mentioned it again. So the pipeline
reads as broken from the outside while every component in it worked.

Two mechanisms, and they are opposites on purpose:

  ESCALATE  An approval that is still worth acting on has to keep asking. Once, at
            creation, into a channel nobody was watching, is not asking. This re-posts the
            interactive card - the one with the buttons - and pushes the founder's phone,
            because a launch post is worth interrupting someone for on the day and worth
            nothing a month later.

  EXPIRE    An approval that has stopped being worth acting on has to LEAVE. Approving a
            month-old launch announcement now would publish something false. And the real
            damage is quieter: twenty-seven rows, most of them dead, is what makes the two
            live ones impossible to find. A queue nobody can triage is a queue nobody opens.

Expiry only ever touches approvals that were given an `expires_at` when they were raised.
The rows already in the table have none, so this cannot retroactively bin a month of
somebody's pending decisions on its first run - that is a judgement call for a person, not
a sweep. See `triage_undated` for the opt-in path.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.repositories.approval_repository import ApprovalRepository
from app.repositories.company_repository import CompanyRepository

log = get_logger(__name__)

#: Approvals that gate something going OUT - to an audience, an inbox, a public URL. These
#: are the ones that rot: the thing they describe is tied to a moment, so a late yes is not
#: a delayed yes, it is a wrong one. Approvals not listed here (an agent review, a hiring
#: step) have no natural shelf life and are never expired.
PUBLISH_TYPES = frozenset({
    "social_post", "multi_channel_post", "social_campaign", "email_campaign",
    "blog_publish", "landing_page_publish",
})

#: How long each kind stays worth acting on. A social post is tied to a week's news; a
#: landing page is tied to a launch that may still be weeks out.
DEFAULT_TTL_HOURS = {
    "social_post": 72,
    "multi_channel_post": 72,
    "social_campaign": 72,        # a week plan - still stale after ~3 days unreviewed
    "email_campaign": 168,        # a send window, not a moment
    "blog_publish": 336,
    "landing_page_publish": 336,
}

#: Marks kept inside `payload` rather than as new columns - the jsonb is already there and
#: an escalation counter does not deserve a migration.
_ESCALATED_AT = "sla_escalated_at"
_ESCALATIONS = "sla_escalations"

#: How many times one approval may be re-asked before the silence is itself the answer.
#: Past this it waits for expiry; nagging forever teaches the founder to mute the channel,
#: which costs every future approval too.
MAX_ESCALATIONS = 3


def ttl_hours_for(type_: str) -> int | None:
    """The shelf life of this kind of approval, or None if it has none."""
    return DEFAULT_TTL_HOURS.get((type_ or "").strip().lower())


def expiry_for(type_: str, *, now: datetime | None = None) -> str | None:
    """The `expires_at` a newly-raised approval of this type should carry."""
    hours = ttl_hours_for(type_)
    if not hours:
        return None
    return ((now or datetime.now(timezone.utc)) + timedelta(hours=hours)).isoformat()


class ApprovalSLA:
    """Chases what is still live and retires what is not. Safe to run every tick."""

    def __init__(self) -> None:
        self._approvals = ApprovalRepository()
        self._companies = CompanyRepository()

    # ── Entry points ──────────────────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        totals = {"escalated": 0, "expired": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"approval SLA: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                r = self.run_for_company(cid, company=c)
                totals["escalated"] += r.get("escalated", 0)
                totals["expired"] += r.get("expired", 0)
            except Exception as e:
                log.warning(f"approval SLA failed for {cid}: {e}")
        return totals

    def run_for_company(self, company_id: str, *, company: dict | None = None) -> dict:
        try:
            pending = self._approvals.get_by_company(company_id, "pending") or []
        except Exception as e:
            log.warning(f"approval SLA: pending lookup failed for {company_id}: {e}")
            return {"escalated": 0, "expired": 0}

        now = datetime.now(timezone.utc)
        # Expire first: an approval past its shelf life must not then be escalated, which
        # would interrupt the founder to ask about something on its way to the bin.
        expired = self._expire_overdue(company_id, pending, now)
        expired_ids = {a["id"] for a in expired}
        escalated = self._escalate_stale(
            company_id, [a for a in pending if a.get("id") not in expired_ids], now,
            company=company)
        return {"escalated": escalated, "expired": len(expired)}

    # ── Expire ────────────────────────────────────────────────────────────────

    def _expire_overdue(self, company_id: str, pending: list[dict],
                        now: datetime) -> list[dict]:
        gone: list[dict] = []
        for a in pending:
            due = _parse(a.get("expires_at"))
            # No expiry recorded = raised before this existed, or a kind with no shelf
            # life. Either way it is not this sweep's business.
            if not due or due > now:
                continue
            aid = a.get("id")
            if not aid:
                continue
            try:
                self._approvals.update_routing(aid, company_id, {
                    "status": "expired",
                    "reviewed_at": now.isoformat(),
                    "feedback": (
                        f"Expired automatically - this was raised "
                        f"{_age_phrase(a.get('created_at'), now)} and what it describes is "
                        f"no longer current. Raise it again if it is still wanted."
                    ),
                })
                gone.append(a)
                log.info(f"approval SLA[{company_id[:8]}]: expired {a.get('type')} "
                         f"'{str(a.get('title'))[:60]}'")
                self._audit(company_id, "approval_expired", a)
            except Exception as e:
                log.warning(f"approval expire failed for {aid}: {e}")
        return gone

    # ── Escalate ──────────────────────────────────────────────────────────────

    def _escalate_stale(self, company_id: str, pending: list[dict], now: datetime,
                        *, company: dict | None = None) -> int:
        after = self._escalate_after_hours(company_id)
        if after is None:
            return 0
        sent = 0
        for a in pending:
            if (a.get("type") or "").strip().lower() not in PUBLISH_TYPES:
                continue          # only things going OUT are time-critical
            payload = a.get("payload") or {}
            if int(payload.get(_ESCALATIONS) or 0) >= MAX_ESCALATIONS:
                continue
            # Re-ask on a cadence, not once: the last ask is what has gone unanswered.
            since = _parse(payload.get(_ESCALATED_AT)) or _parse(a.get("created_at"))
            if not since or (now - since) < timedelta(hours=after):
                continue
            if self._push(company_id, a, now, company=company):
                sent += 1
        return sent

    def _escalate_after_hours(self, company_id: str) -> float | None:
        """Reuses the same guardrail the stale-approval briefing alert honours, so a company
        states its patience once."""
        try:
            from app.services.company.guardrail_service import GuardrailService
            g = GuardrailService().get_guardrails(company_id) or {}
            if not g.get("monitoring_enabled", True):
                return None
            hours = g.get("alert_stale_approval_hours")
            return float(hours) if hours is not None else None
        except Exception:
            return None

    def _push(self, company_id: str, approval: dict, now: datetime,
              *, company: dict | None = None) -> bool:
        """Re-post the card, then buzz the phone. Independent: Slack failing must not cost
        the WhatsApp nudge, which is the one that reaches them away from a desk."""
        aid = approval["id"]
        title = str(approval.get("title") or "Approval")
        type_ = (approval.get("type") or "").strip().lower()
        payload = approval.get("payload") or {}
        age = _age_phrase(approval.get("created_at"), now)
        detail = _preview(type_, payload)
        expires = _parse(approval.get("expires_at"))
        deadline = (f" It expires {_age_phrase(expires.isoformat(), now, future=True)}."
                    if expires else "")

        reached = False
        try:
            from app.core.config import SLACK_APPROVALS_CHANNEL
            from app.services.social.slack_service import notify, post_approval_card
            # The interactive card, again - the decision is two clicks from here, which is
            # the entire reason the first one existed.
            posted = post_approval_card(
                company_id, approval_id=aid, title=f"Still waiting ({age}): {title}",
                risk=str(approval.get("risk_level") or ""), detail=detail,
                channel=SLACK_APPROVALS_CHANNEL)
            if not posted:
                notify(company_id,
                       f":alarm_clock: *Waiting {age} on you*\n{title}\n\n{detail}\n\n"
                       f"Nothing publishes until you decide.{deadline}",
                       channel=SLACK_APPROVALS_CHANNEL)
            reached = True
        except Exception as e:
            log.warning(f"approval escalation to Slack failed for {aid}: {e}")

        try:
            owner = (company or {}).get("owner_id") or self._owner(company_id)
            if owner:
                from app.services.social.digest_delivery import _to_whatsapp
                seen: dict = {"refs": {}}
                _to_whatsapp(owner,
                             f"*Waiting {age} on you*\n\n{title}\n\n{detail}\n\n"
                             f"Nothing publishes until you decide.{deadline}",
                             seen, "approval_escalation")
                reached = reached or bool(seen.get("whatsapp"))
        except Exception as e:
            log.warning(f"approval escalation to WhatsApp failed for {aid}: {e}")

        if not reached:
            return False
        try:
            self._approvals.update_routing(aid, company_id, {"payload": {
                **payload,
                _ESCALATED_AT: now.isoformat(),
                _ESCALATIONS: int(payload.get(_ESCALATIONS) or 0) + 1,
            }})
        except Exception as e:
            # Losing the mark means re-asking next tick. Better than the alternative -
            # a mark written for a push that never went out silences it forever.
            log.warning(f"approval escalation mark not written for {aid}: {e}")
        log.info(f"approval SLA[{company_id[:8]}]: escalated {type_} '{title[:50]}' ({age})")
        return True

    # ── Opt-in triage for what predates this ─────────────────────────────────

    def triage_undated(self, company_id: str, *, older_than_hours: float,
                       dry_run: bool = True) -> dict:
        """Expire publish approvals that carry no `expires_at` and are older than a cutoff.

        Deliberately NOT part of the tick. The rows this would touch were raised before any
        shelf life existed, so nobody agreed to a deadline for them - binning a month of
        somebody's pending decisions is a call for a person to make, once, with the list in
        front of them. Hence `dry_run` defaulting to True.
        """
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=older_than_hours)
        try:
            pending = self._approvals.get_by_company(company_id, "pending") or []
        except Exception as e:
            return {"error": str(e)}

        hits = [a for a in pending
                if (a.get("type") or "").strip().lower() in PUBLISH_TYPES
                and not a.get("expires_at")
                and (_parse(a.get("created_at")) or now) < cutoff]
        out = {"matched": len(hits), "expired": 0, "dry_run": dry_run,
               "items": [{"id": a.get("id"), "type": a.get("type"),
                          "title": a.get("title"), "created_at": a.get("created_at")}
                         for a in hits]}
        if dry_run:
            return out
        for a in hits:
            try:
                self._approvals.update_routing(a["id"], company_id, {
                    "status": "expired", "reviewed_at": now.isoformat(),
                    "feedback": (f"Expired in bulk triage - raised "
                                 f"{_age_phrase(a.get('created_at'), now)} and never "
                                 f"actioned. Raise it again if it is still wanted."),
                })
                out["expired"] += 1
                self._audit(company_id, "approval_expired", a)
            except Exception as e:
                log.warning(f"triage expire failed for {a.get('id')}: {e}")
        return out

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _owner(self, company_id: str) -> str | None:
        try:
            return (self._companies.find_one(id=company_id) or {}).get("owner_id")
        except Exception:
            return None

    @staticmethod
    def _audit(company_id: str, action: str, approval: dict) -> None:
        try:
            from app.services.company.audit_service import AuditService
            AuditService().log(
                company_id, action,
                f"{action.replace('_', ' ').title()}: {approval.get('title')}",
                entity_type="approval", entity_id=approval.get("id"),
                payload={"type": approval.get("type"),
                         "created_at": approval.get("created_at")})
        except Exception as e:
            log.debug(f"approval SLA audit skipped: {e}")


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _age_phrase(created, now: datetime, *, future: bool = False) -> str:
    """"3 days", "5 hours" - the number is what makes the ask land."""
    dt = _parse(created)
    if not dt:
        return "a while"
    delta = (dt - now) if future else (now - dt)
    hours = delta.total_seconds() / 3600.0
    if hours < 0:
        return "now"
    if hours < 48:
        n = max(1, round(hours))
        return f"{n} hour{'s' if n != 1 else ''}"
    n = round(hours / 24)
    return f"{n} day{'s' if n != 1 else ''}"


def _preview(type_: str, payload: dict) -> str:
    """What is actually being approved, short enough to decide from a phone.

    The point of escalating is that the founder should not have to open the app to know
    what they are saying yes to - so the copy travels with the ask.
    """
    payload = payload or {}
    for field in ("post_copy", "body", "subject", "summary", "content", "headline"):
        text = str(payload.get(field) or "").strip()
        if text:
            head = text if len(text) <= 400 else text[:400].rstrip() + "…"
            where = payload.get("platform") or payload.get("channel")
            return (f"_{where}_\n{head}" if where else head)
    variants = payload.get("variants")
    if isinstance(variants, list) and variants:
        where = ", ".join(str(v.get("platform") or "?") for v in variants[:5])
        first = str((variants[0] or {}).get("post_copy") or "").strip()
        head = first if len(first) <= 320 else first[:320].rstrip() + "…"
        return f"_{where}_\n{head}"
    posts = payload.get("posts")
    if isinstance(posts, list) and posts:
        n = len(posts)
        where = ", ".join(sorted({str(p.get("platform") or "?") for p in posts[:8]}))
        first = str((posts[0] or {}).get("post_copy") or "").strip()
        head = first if len(first) <= 280 else first[:280].rstrip() + "…"
        return f"_{n} posts · {where}_\n{head}"
    return "(no preview available - open the app to see it)"
