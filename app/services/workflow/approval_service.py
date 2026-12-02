"""
Approval Service - human-in-the-loop for risky agent actions.

Workflow gates pause the engine until a human approves on the Approvals page.
There is no timeout - a user can return hours later and the run resumes from
the same gate. On rejection the workflow service builds a revised plan.
"""

import re
from datetime import datetime, timezone

from app.repositories.approval_repository import ApprovalRepository
from app.repositories.department_authority_repository import DepartmentAuthorityRepository
from app.repositories.company_repository import CompanyRepository
from app.repositories.user_repository import UserRepository
from app.services.company.rbac_service import RbacService
from app.core.logger import get_logger

#: The one approval type that can rewrite itself, because it owns a writer. Named here
#: rather than imported so this module does not pull the reply service in at import time.
APPROVAL_TYPE_INBOUND_REPLY = "inbound_reply"

log = get_logger(__name__)


_ADS_DRAFT_FIELDS = (
    "platform", "objective", "budget", "audience", "targeting", "creative_angle",
    "landing_url", "final_url", "keywords", "headlines", "descriptions", "campaign_name",
    "budget_period", "locations", "ad_groups", "sitelinks", "callouts", "lead_form",
    "site_images", "long_headline", "business_name", "campaign_type", "language",
    "bidding_strategy", "target_cpa", "conversion_goal",
)


def _apply_campaign_edits(payload: dict, edits: dict) -> dict:
    """The next reviewer and executor see the same draft; currency remains account-owned."""
    from app.utils.money import parse_money
    out = {**payload, **{key: edits[key] for key in _ADS_DRAFT_FIELDS if key in edits}}
    if "budget" in edits:
        out.pop("budget_written_in", None)
        amount, named = parse_money(out.get("budget"))
        if amount is not None:
            out["budget"] = amount
            if named and named != str(out.get("budget_currency") or "").upper():
                out["budget_written_in"] = named
    currency = str(edits.get("budget_currency") or "").upper()
    if currency and currency != str(out.get("budget_currency") or "").upper():
        out["budget_written_in"] = currency
    return out


class ApprovalService:

    def __init__(self):
        self._approvals = ApprovalRepository()
        self._authorities = DepartmentAuthorityRepository()
        self._companies = CompanyRepository()
        self._users = UserRepository()
        self._rbac = RbacService()

    def _reviewer_name(self, reviewer_id: str | None) -> str | None:
        """An audit entry that cannot name its actor is not much of an audit trail."""
        if not reviewer_id:
            return None
        return self._users.get_display_names([reviewer_id]).get(str(reviewer_id))

    def get_approvals(
        self,
        company_id: str,
        status: str | None = None,
        *,
        user_id: str | None = None,
        rbac: dict | None = None,
    ) -> list:
        rows = self._approvals.get_by_company(company_id, status)
        if not rbac or rbac.get("is_full_access"):
            return rows
        uid = user_id or rbac.get("user_id")
        filtered = []
        for r in rows:
            stage = (r.get("approval_stage") or "ceo").lower()
            if stage == "department_authority" and r.get("assigned_to_user_id") == uid:
                filtered.append(r)
            elif stage == "ceo" and self._rbac.has_permission(rbac, "approvals.review_ceo"):
                filtered.append(r)
        return filtered

    def request_approval(
        self,
        company_id: str,
        title: str,
        type: str,
        payload: dict,
        *,
        department_id: str | None = None,
        risk_level: str = "medium",
        created_by: str | None = None,
        expires_at: str | None = None,
    ) -> dict | None:
        """Create a pending approval gating an action. Returns the approval row.

        `expires_at` defaults per type - a social post is tied to a week's news and stops
        being worth publishing long before a landing page does. Pass it explicitly to
        override; the types with no natural shelf life (an agent review, a hiring step) get
        none. ApprovalSLA is what acts on it.
        """
        payload, unpostable = self._only_postable(type, payload)
        if payload is None:
            log.warning(f"approval not raised: {type} '{title}' - {unpostable}")
            return None
        from app.core.standing_approval import stamp
        payload, goes_out = stamp(company_id, type, payload)   # a routine run's own items go out after it
        if type == "social_campaign":
            # The count in the title follows what is actually in the card.
            title = re.sub(r"\(\d+ posts\)", f"({len(payload.get('posts') or [])} posts)", title)
        if expires_at is None:
            from app.services.workflow.approval_sla_service import expiry_for
            expires_at = expiry_for(type)
        row = self._approvals.create(
            company_id, title, type, payload,
            department_id=department_id, risk_level=risk_level, created_by=created_by,
            expires_at=expires_at,
        )
        if row:
            self._route_new_approval(company_id, department_id, row)
            row = self._approvals.get_by_id(row["id"], company_id) or row
            log.info(f"Approval requested: {type} '{title}' risk={risk_level} company={company_id}")
            from app.services.company import activity_log
            activity_log.record(
                company_id, "approval_requested", actor_type="agent", actor_name=created_by or "Your team",
                entity_type="approval", entity_id=row["id"], entity_title=title, department_id=department_id,
            )
            # An approval is the one thing that actually needs the founder, so surface it in
            # Slack. Preferred: an interactive card they can approve/reject in place. If the
            # bot can't post it (no token / not this workspace), fall back to a plain nudge
            # that sends them to the app. Fire-and-forget.
            if not goes_out:                          # the routine releases it; no one is asked
                try:
                    from app.services.social.slack_service import notify, post_approval_card
                    from app.core.config import SLACK_APPROVALS_CHANNEL
                    detail = self._approval_detail(type, payload)
                    posted = post_approval_card(
                        company_id, approval_id=row["id"], title=title, risk=risk_level,
                        detail=detail, requested_by=created_by or "",
                        channel=SLACK_APPROVALS_CHANNEL,
                    )
                    if not posted:
                        who = f" (from {created_by})" if created_by else ""
                        notify(company_id,
                               f":hourglass_flowing_sand: *Approval needed*{who}\n{title}\n"
                               f"Risk: {risk_level}. Open Agentra → Approvals to review.",
                               channel=SLACK_APPROVALS_CHANNEL)
                except Exception:
                    pass
                # And the founder's phone, which is where they are when they are not at a
                # desk. Independent of Slack rather than a fallback for it: the two reach
                # different moments, and a workspace with no Slack should not therefore have
                # no notification at all. Whichever button is tapped first decides it; the
                # second one finds it already settled and says so.
                try:
                    from app.services.social.whatsapp_service import post_approval_card as wa_card
                    wa_card(company_id, approval_id=row["id"], title=title,
                            risk=risk_level, detail=self._approval_detail(type, payload),
                            # The type decides how much of the detail survives the trim:
                            # a reply draft IS the decision and must arrive whole.
                            kind=type)
                except Exception:
                    pass
            try:
                from app.services.company.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_requested",
                    f"Approval requested: {title}",
                    actor_type="agent" if created_by else "system",
                    actor_name=created_by,
                    entity_type="approval",
                    entity_id=row.get("id"),
                    payload={"type": type, "risk_level": risk_level, **(payload or {})},
                    workflow_run_id=(payload or {}).get("workflow_run_id"),
                    department_id=department_id,
                )
            except Exception as e:
                log.warning(f"approval audit failed: {e}")
        return row

    @staticmethod
    def _only_postable(type_: str, payload: dict) -> tuple[dict | None, str]:
        """A post the founder is asked to publish has to be a post.

        Every social approval passes through here, whoever raised it. Measured on a real
        workspace: a week's Approve-all card carried "I don't have a confirmed price I can
        quote here - I'll check and come back" as a tweet, and the publish tick raised three
        approvals to post "" from empty plan slots. A holding reply or an empty caption is
        dropped from the card; with nothing left, no card is raised. (None, why) then."""
        if type_ not in ("social_post", "social_campaign", "multi_channel_post"):
            return payload, ""
        from app.services.content.ended import is_refusal

        def unpostable(copy) -> str:
            text = str(copy or "").strip()
            if not text:
                return "no copy"
            return "a holding reply, not a post" if is_refusal(text) else ""

        p = dict(payload or {})
        key = {"social_campaign": "posts", "multi_channel_post": "variants"}.get(type_)
        items = p.get(key) if key else None
        if not isinstance(items, list):
            why = unpostable(p.get("post_copy"))
            return (None, why) if why else (p, "")
        kept, dropped = [], []
        for i, item in enumerate(items):
            why = unpostable(item.get("post_copy")) if isinstance(item, dict) else "not a post"
            if why:
                dropped.append({"index": i, "reason": why,
                                "platform": item.get("platform") if isinstance(item, dict) else None})
            else:
                kept.append(item)
        if not kept:
            return None, "; ".join(f"{d.get('platform') or d['index']}: {d['reason']}" for d in dropped)
        if dropped:
            log.warning(f"{type_}: {len(dropped)} item(s) left out - "
                        + "; ".join(d["reason"] for d in dropped))
            p[key] = kept
            if type_ == "social_campaign":
                p["skipped"] = list(p.get("skipped") or []) + dropped
            if type_ == "multi_channel_post":
                p["post_copy"] = kept[0].get("post_copy")
        return p, ""

    @staticmethod
    def _approval_detail(type_: str, payload: dict) -> str:
        """A short human preview of what's being approved, for the Slack card - so the
        decision can be made from the message instead of opening the app. Draws from
        whichever field carries the substance for this approval type."""
        payload = payload or {}
        if type_ == "social_post":
            copy = (payload.get("post_copy") or "").strip()
            platform = (payload.get("platform") or "").strip()
            head = f"Post to {platform}:" if platform else "Post:"
            return f"{head}\n{copy[:600]}" if copy else head
        if type_ == "social_campaign":
            posts = [p for p in (payload.get("posts") or []) if isinstance(p, dict)]
            n = len(posts)
            campaign = (payload.get("campaign") or "Social campaign").strip()
            plats = sorted({str(p.get("platform") or "?").lower() for p in posts if p.get("platform")})
            where = ", ".join(plats) if plats else "social"
            lines = [f"{n} posts · {where} · {campaign}"]
            for p in posts[:2]:
                plat = (p.get("platform") or "?").strip()
                copy = (p.get("post_copy") or "").strip()
                if copy:
                    snippet = copy if len(copy) <= 180 else copy[:180].rstrip() + "…"
                    lines.append(f"• {plat}: {snippet}")
            if n > 2:
                lines.append(f"…and {n - 2} more")
            return "\n".join(lines)
        if type_ == "inbound_reply":
            # The unanswered part first: it is the only thing on this card the founder,
            # and not Alex, has to supply - and the only reason to open the app.
            head = [f"Reply to {(payload.get('to') or 'a customer').strip()}"
                    + (f" from {payload['reply_from']}" if payload.get("reply_from") else "")]
            if payload.get("unknowns"):
                head.append(f":warning: I could not answer: {payload['unknowns']}")
            body = (payload.get("body") or "").strip()
            return "\n".join(head + ([body[:600]] if body else []))
        if type_ == "promise_reply":
            # What was promised leads: it is what the founder is checking the draft against.
            head = [f"Send to {(payload.get('to') or 'them').strip()}"
                    + (f" from {payload['reply_from']}" if payload.get("reply_from") else "")]
            if payload.get("promised"):
                head.append(f"You promised: {str(payload['promised'])[:200]}")
            body = (payload.get("body") or "").strip()
            return "\n".join(head + ([body[:600]] if body else []))
        if type_ == "email_campaign":
            subj = (payload.get("subject_line") or "").strip()
            seg = (payload.get("segment") or "").strip()
            when = (payload.get("send_at_label") or payload.get("send_at") or "").strip()
            body = (payload.get("body") or "").strip()
            # The card is what gets approved: the time it goes out and the email itself.
            return "\n".join([f"Email: *{subj}*"]
                             + ([f"Segment: {seg}"] if seg else [])
                             + ([f"Sends: {when}"] if when else [])
                             + ([body[:600]] if body else []))
        if type_ == "ads_bid_change":
            from app.core.money import money as _money
            currency = payload.get("currency")
            # The card has to carry the numbers. A founder approving "change 4 bids" from
            # a title alone is approving a rate of spend they have not been shown.
            rows = [c for c in (payload.get("changes") or []) if isinstance(c, dict)]
            lines = [f"{len(rows)} keyword bid change(s) on "
                     f"*{payload.get('campaign_name') or 'a campaign'}*"]
            for c in rows[:4]:
                was, now = c.get("current_bid"), c.get("new_bid")
                money = (f"{_money(was, currency)} → {_money(now, currency)}" if was else f"→ {_money(now, currency)}")
                cost = c.get("cost")
                spent = f" · spent {_money(cost, currency)}, {c.get('conversions') or 0:g} conv" if cost else ""
                lines.append(f"• {c.get('keyword')}: {money}{spent}")
            if len(rows) > 4:
                lines.append(f"…and {len(rows) - 4} more")
            return "\n".join(lines)
        if type_ == "ads_campaign_pause":
            camp = payload.get("campaign_name") or "a campaign"
            reason = (payload.get("reason") or "").strip()
            data = payload.get("data") or {}
            spend = data.get("spend")
            lines = [f"Pause Google Ads campaign *{camp}*"]
            # Labelled with the account's currency when known, bare otherwise - never "$"
            # on an account that bills in something else.
            from app.core.money import money as _money
            cur = payload.get("currency") or data.get("currency") or payload.get("budget_currency")
            if spend is not None:
                lines.append(f"Spend {_money(spend, cur, decimals=0)}, "
                             f"{data.get('conversions') or 0:g} conv "
                             f"over {data.get('days') or '?'}d")
            if reason:
                lines.append(reason[:400])
            return "\n".join(lines)
        if type_ == "ads_budget_change":
            camp = payload.get("campaign_name") or "a campaign"
            was, now = payload.get("was_budget"), payload.get("daily_budget")
            from app.core.money import money as _money
            cur = payload.get("currency") or payload.get("budget_currency")
            money = (f"{_money(was, cur, decimals=0)} → {_money(now, cur, decimals=0)}/day"
                     if was is not None and now is not None
                     else f"→ {_money(now, cur, decimals=0)}/day" if now is not None
                     else "budget change")
            reason = (payload.get("reason") or "").strip()
            lines = [f"Budget on *{camp}*: {money}"]
            if reason:
                lines.append(reason[:400])
            return "\n".join(lines)
        if type_ == "ads_campaign_enable":
            return (f"Turn ON Google Ads campaign *{payload.get('campaign_name') or '?'}* - "
                    "it starts spending its daily budget immediately")
        if type_ == "ads_keywords_added":
            words = [str(w) for w in (payload.get("keywords") or [])]
            more = f" …and {len(words) - 8} more" if len(words) > 8 else ""
            return (f"Add {len(words)} keyword(s) ({payload.get('match_type') or 'phrase'}) to "
                    f"*{payload.get('campaign_name') or '?'}*: {', '.join(words[:8])}{more}")
        if type_ == "ads_campaign":
            plat = payload.get("platform") or "ads"
            budget = payload.get("budget")
            from app.core.money import money as _money
            per = "/month" if (payload.get("budget_period") or "") == "monthly" else "/day"
            parts = [f"Launch {plat} campaign"]
            if budget is not None:
                parts.append(f"budget {_money(budget, payload.get('budget_currency'), decimals=0)}{per}")
            if payload.get("ad_groups"):
                parts.append(f"{len(payload['ad_groups'])} ad groups")
            if payload.get("sitelinks"):
                parts.append(f"{len(payload['sitelinks'])} sitelinks")
            if payload.get("lead_form"):
                parts.append("lead form")
            return " · ".join(parts)
        # Generic: a summary if present, else nothing (the title already carries the gist).
        return (payload.get("summary") or "").strip()[:600]

    def _route_new_approval(
        self, company_id: str, department_id: str | None, row: dict,
    ) -> None:
        approval_id = row.get("id")
        if not approval_id:
            return
        head = None
        if department_id:
            head = self._authorities.get_department_head(company_id, department_id)
        if head and head.get("user_id"):
            self._approvals.update_routing(approval_id, company_id, {
                "approval_stage": "department_authority",
                "assigned_to_user_id": head["user_id"],
            })
            return
        company = self._companies.find_one(id=company_id)
        owner_id = company.get("owner_id") if company else None
        self._approvals.update_routing(approval_id, company_id, {
            "approval_stage": "ceo",
            "assigned_to_user_id": owner_id,
        })

    # Risk ranks, so "up to medium" is a comparison rather than a list to keep in sync.
    _RISK_ORDER = {"low": 1, "medium": 2, "high": 3}
    # Defaults when a department has set no authority of its own: a head may finalise
    # ordinary work, but anything that spends money or carries high risk reaches the
    # founder. Silence should never widen someone's authority.
    _DEFAULT_MAX_RISK = "medium"
    _DEFAULT_MAX_AMOUNT = 0.0

    def _within_department_authority(self, company_id: str, approval: dict) -> tuple[bool, str]:
        """Can the department head finalise this, or must the CEO see it?"""
        dept_id = approval.get("department_id")
        authority: dict = {}
        if dept_id:
            try:
                rows = (self._approvals._db.table("departments")
                        .select("approval_authority,name").eq("id", dept_id)
                        .limit(1).execute()).data or []
                if rows:
                    authority = rows[0].get("approval_authority") or {}
            except Exception as e:
                # Before migration 059 the column doesn't exist. Fail closed: the CEO
                # keeps seeing everything, which is the behaviour that existed before.
                log.debug(f"approval authority lookup failed: {e}")
                return False, "department authority not configured"

        max_risk = str(authority.get("max_risk") or self._DEFAULT_MAX_RISK).lower()
        try:
            max_amount = float(authority.get("max_amount", self._DEFAULT_MAX_AMOUNT))
        except (TypeError, ValueError):
            max_amount = self._DEFAULT_MAX_AMOUNT

        risk = str(approval.get("risk_level") or "medium").lower()
        if self._RISK_ORDER.get(risk, 3) > self._RISK_ORDER.get(max_risk, 2):
            return False, f"{risk} risk exceeds this department's limit of {max_risk}"

        amount = self._approval_amount(approval)
        if amount is not None and amount > max_amount:
            return False, (f"spends {amount:g}, above the {max_amount:g} this department "
                           "can approve alone")
        return True, (f"{risk} risk"
                      + (f", {amount:g} spend" if amount is not None else ", no spend"))

    @staticmethod
    def _approval_amount(approval: dict) -> float | None:
        """Money at stake, if this approval spends any."""
        payload = approval.get("payload") or {}
        for key in ("budget", "amount", "total_budget", "spend", "value"):
            raw = payload.get(key)
            if raw is None:
                continue
            try:
                return float(str(raw).replace(",", "").strip())
            except (TypeError, ValueError):
                continue
        return None

    def revise_approval(
        self,
        approval_id: str,
        company_id: str,
        *,
        body: str | None = None,
        instruction: str | None = None,
        reviewer_id: str | None = None,
    ) -> dict | None:
        """Change what is being approved, instead of only saying yes or no to it.

        APPROVE AND REJECT ARE NOT THE WHOLE ANSWER. Most of what a founder wants to do with
        a draft is neither: move the date, soften a line, drop a sentence they would never
        say. With two buttons the only way to express that is Reject - which throws the
        draft away, tells the system nothing about what was wrong, and leaves them to write
        it themselves. Measured here: seven rejections, all of them ending that way.

        TWO WAYS IN, because the surfaces differ. In the app they edit the text and send it
        back - `body` replaces what is there, no model involved, and what they typed is
        exactly what will go out. From Slack or WhatsApp they type an instruction ("make it
        shorter", "say Friday not Thursday") - `instruction` re-drafts, because nobody
        rewrites an email on their phone.

        STAYS PENDING EITHER WAY. A revision is not a decision, and a version they have not
        read yet must not be one keystroke from a customer's inbox.
        """
        approval = self._approvals.get_by_id(approval_id, company_id)
        if not approval:
            return None

        if (approval.get("status") or "").lower() != "pending":
            log.info(f"revise: approval {str(approval_id)[:8]} is "
                     f"{approval.get('status')}, not pending - refused")
            return None

        payload = dict(approval.get("payload") or {})
        new_body = (body or "").strip()

        if not new_body and (instruction or "").strip():
            new_body = self._redraft(approval, payload, instruction.strip())
            if not new_body:
                return None
        if not new_body:
            return None

        payload["body"] = new_body
        # The founder's own words are no longer a draft with open questions attached: they
        # wrote it, so the caveat that something was missing is theirs to have resolved.
        if body:
            payload.pop("unknowns", None)

        updated = self._approvals.update_routing(approval_id, company_id, {
            "payload": payload,
            "revision_number": int(approval.get("revision_number") or 0) + 1,
        })
        if updated:
            log.info(f"approval {str(approval_id)[:8]} revised to v"
                     f"{updated.get('revision_number')} "
                     f"({'edited' if body else 'redrafted from an instruction'})")
        return updated

    def _redraft(self, approval: dict, payload: dict, instruction: str) -> str:
        """Rewrite the draft to follow one instruction, keeping everything else.

        Runs through the same writer that produced it, so the rules it already follows -
        no invented facts, the company's voice, the unknowns discipline - still apply. A
        second, looser path here would be a way to say things the first path forbids.
        """
        if (approval.get("type") or "") != APPROVAL_TYPE_INBOUND_REPLY:
            # Only the reply type knows how to rewrite itself. Anything else would need its
            # own writer, and guessing at one would edit a payload nobody validated.
            log.info(f"revise: no redraft path for type {approval.get('type')}")
            return ""
        try:
            from app.db.client import supabase
            from app.services.inbox.inbound_reply_service import InboundReplyService

            rows = (supabase.table("inbound_emails").select("*")
                    .eq("id", payload.get("email_id")).limit(1).execute().data or [])
            if not rows:
                return ""
            written = InboundReplyService().rewrite(rows[0], payload.get("body") or "",
                                                    instruction)
            return (written or {}).get("body") or ""
        except Exception as e:
            log.warning(f"revise: redraft failed: {e}")
            return ""

    def review_approval(
        self,
        approval_id: str,
        company_id: str,
        status: str,
        feedback: str | None = None,
        *,
        reviewer_id: str | None = None,
        rbac: dict | None = None,
        edited_inputs: dict | None = None,
        via_slack: bool = False,
        decided_by: str | None = None,
    ) -> dict | None:
        """Approve/reject. On approve, execute the stored action and resume workflows.

        decided_by names a standing decision (a routine the founder approved once) acting
        in place of a person; it is recorded as such and never taught as the founder's taste.

        via_slack means the decision came from a Slack approval card, which rewrites itself
        to the outcome - so the redundant Slack outcome nudge is suppressed to avoid a
        double post in the same channel."""
        approval = self._approvals.get_by_id(approval_id, company_id)
        if not approval:
            return None

        if rbac and reviewer_id:
            company = self._companies.find_one(id=company_id)
            owner_id = company.get("owner_id") if company else None
            if not self._rbac.can_review_approval(
                {**rbac, "user_id": reviewer_id}, approval, owner_id,
            ):
                from app.core.exceptions import ForbiddenException
                raise ForbiddenException("You cannot review this approval")

        if approval.get("type") == "ads_campaign":
            prior = approval.get("payload") or {}
            if isinstance(prior.get("edited_inputs"), dict):
                approval = {**approval, "payload": _apply_campaign_edits(prior, prior["edited_inputs"])}

        if (approval.get("status") or "").lower() != "pending":
            log.info(f"Approval {approval_id} already {approval.get('status')} - no-op")
            return approval

        updated = self._approvals.review(
            approval_id, company_id, status, feedback, reviewer_id=reviewer_id,
        )
        log.info(f"Approval {approval_id} -> {status}")

        reviewer_name = decided_by or self._reviewer_name(reviewer_id)
        if status in ("approved", "rejected"):
            from app.services.company import activity_log
            activity_log.record(
                company_id, "approval_approved" if status == "approved" else "approval_rejected",
                actor_type="human", actor_id=reviewer_id, actor_name=reviewer_name or "A teammate",
                entity_type="approval", entity_id=approval_id, entity_title=approval.get("title"),
                department_id=approval.get("department_id"),
            )
        stage = (approval.get("approval_stage") or "ceo").lower()

        # Department authority approved → final if it sits inside the authority their
        # department carries, otherwise up to the CEO. Escalating everything made the
        # head a speed bump rather than a decision-maker; escalating nothing would put
        # spend and high-risk actions beyond the founder's sight. The line between
        # those is what a department's authority actually means.
        if status == "approved" and stage == "department_authority":
            payload = dict(approval.get("payload") or {})
            payload["department_review"] = {
                "approved_by": reviewer_id,
                "feedback": feedback,
            }
            if edited_inputs:
                # The head's edits become the new baseline, whether this executes now
                # or the CEO reviews it next.
                payload["edited_inputs"] = {**(payload.get("edited_inputs") or {}), **edited_inputs}
                payload["inputs"] = {**(payload.get("inputs") or {}), **edited_inputs}
                if approval.get("type") == "ads_campaign":
                    payload = _apply_campaign_edits(payload, edited_inputs)

            within, reason = self._within_department_authority(company_id, approval)
            if not within:
                company = self._companies.find_one(id=company_id)
                owner_id = company.get("owner_id") if company else None
                payload["escalated_because"] = reason
                self._approvals.update_routing(approval_id, company_id, {
                    "approval_stage": "ceo",
                    "assigned_to_user_id": owner_id,
                    "status": "pending",
                    "payload": payload,
                })
                log.info(f"Approval {approval_id} escalated to CEO - {reason}")
                return self._approvals.get_by_id(approval_id, company_id)

            # Final at the department: record the decision and fall through to execute.
            payload["decided_at_department"] = True
            self._approvals.update_routing(approval_id, company_id, {"payload": payload})
            approval = {**approval, "payload": payload}
            log.info(f"Approval {approval_id} finalised by department authority - {reason}")

        payload = dict(approval.get("payload") or {})
        workflow_run_id = payload.get("workflow_run_id")

        if status == "approved":
            if stage != "ceo" and (approval.get("approval_stage") or "").lower() != "ceo":
                return updated
            # The designer learns from this - see design_feedback_service.
            if not decided_by:                                # only a person's yes teaches taste
                from app.services.content.design_feedback_service import record_from_approval
                record_from_approval(company_id, approval, "approved", feedback)
            # Founder edits must reach the executor. Previously edited_inputs were only
            # persisted AFTER _execute_approved, so "Approve all" with rewritten copies
            # still published the draft the agent wrote.
            if edited_inputs:
                payload = dict(approval.get("payload") or {})
                payload["edited_inputs"] = {
                    **(payload.get("edited_inputs") or {}), **edited_inputs,
                }
                for k in (
                    "posts", "variants", "post_copy",
                    # A reply to a customer: the founder rewriting the body IS the review.
                    # Without these the edited text sat in edited_inputs and Alex's original
                    # draft went out - on an email that cannot be recalled.
                    "subject", "body", "to",
                    # Paid ads launch fields (AdsCampaignApprovalCard edits).
                    "platform", "objective", "budget", "audience", "targeting",
                    "creative_angle", "landing_url", "final_url", "keywords",
                    "headlines", "descriptions", "campaign_name", "status",
                    "budget_period", "locations", "ad_groups", "sitelinks", "callouts",
                    "lead_form", "site_images", "long_headline", "business_name",
                    "campaign_type", "language", "bidding_strategy", "target_cpa", "conversion_goal",
                ):
                    if k in edited_inputs:
                        payload[k] = edited_inputs[k]
                if approval.get("type") == "ads_campaign":
                    payload = _apply_campaign_edits(payload, edited_inputs)
                if "inputs" in edited_inputs and isinstance(edited_inputs["inputs"], dict):
                    payload["inputs"] = {
                        **(payload.get("inputs") or {}), **edited_inputs["inputs"],
                    }
                approval = {**approval, "payload": payload}
            result = self._execute_approved(approval)
            payload["execution_result"] = result
            # Tell Slack the outcome - an approval nudge without a resolution leaves the
            # team wondering. Skip it when the decision came from a Slack card, which already
            # rewrites itself to the outcome. Fire-and-forget.
            if not via_slack:
                try:
                    from app.services.social.slack_service import notify
                    from app.core.config import SLACK_APPROVALS_CHANNEL
                    st = result.get("status", "done")
                    notify(company_id,
                           f":white_check_mark: *Approved:* {approval.get('title', 'request')}"
                           f" - {st.replace('_', ' ')}.",
                           channel=SLACK_APPROVALS_CHANNEL)
                except Exception:
                    pass
            # Combine any manager edits (stored earlier) with the CEO's own edits.
            combined_edits = {**(payload.get("edited_inputs") or {}), **(edited_inputs or {})}
            if combined_edits and stage == "ceo":
                payload["edited_inputs"] = combined_edits
            try:
                from app.services.company.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_reviewed",
                    f"Approved: {approval.get('title', 'request')}",
                    actor_type="user",
                    actor_id=reviewer_id,
                    actor_name=reviewer_name,
                    entity_type="approval",
                    entity_id=approval_id,
                    payload={"status": status, "feedback": feedback, "type": approval.get("type")},
                    workflow_run_id=workflow_run_id,
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"approval review audit failed: {e}")
            try:
                self._approvals._db.table("approvals").update(
                    {"payload": payload}
                ).eq("id", approval_id).eq("company_id", company_id).execute()
            except Exception as e:
                log.warning(f"Could not persist execution result: {e}")
            if updated is not None:
                updated["execution_result"] = result

            if workflow_run_id and approval.get("type") == "human_task_review":
                try:
                    from app.services.workflow.workflow_service import WorkflowService
                    output = (combined_edits or {}).get("output", payload.get("submitted_output"))
                    task = {
                        "id": payload.get("task_id"),
                        "workflow_run_id": workflow_run_id,
                        "workflow_step_id": payload.get("workflow_step_id"),
                        "assigned_to": None,
                        "output": output,
                    }
                    wf_run = WorkflowService().resume_from_human_task(task)
                    if updated is not None:
                        updated["workflow_run"] = wf_run
                        if wf_run:
                            updated["workflow_resumed"] = True
                except Exception as e:
                    log.error(f"Workflow resume (human_task_review) failed for approval {approval_id}: {e}")
                    if updated is not None:
                        updated["workflow_resume_error"] = str(e)[:200]
            elif workflow_run_id:
                try:
                    from app.services.workflow.workflow_service import WorkflowService
                    wf = WorkflowService()
                    wf_run = wf.resume_from_approval(
                        approval, approved=True, feedback=feedback,
                        edited_inputs=combined_edits if stage == "ceo" else None,
                    )
                    if updated is not None:
                        updated["workflow_run"] = wf_run
                        if wf_run:
                            updated["workflow_resumed"] = True
                    self._notify_chat_workflow_update(
                        company_id, wf_run, approved=True,
                    )
                except Exception as e:
                    log.error(f"Workflow resume failed for approval {approval_id}: {e}")
                    if updated is not None:
                        updated["workflow_resume_error"] = str(e)[:200]

        elif status == "rejected" and approval.get("type") == "human_task_review":
            try:
                from app.services.workflow.task_service import TaskService
                task_id = payload.get("task_id")
                if task_id:
                    TaskService().update_task(task_id, company_id, {"status": "in_progress"})
                from app.services.company.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_reviewed",
                    f"Rejected: {approval.get('title', 'request')}",
                    actor_type="user",
                    actor_id=reviewer_id,
                    actor_name=reviewer_name,
                    entity_type="approval",
                    entity_id=approval_id,
                    payload={"status": status, "feedback": feedback, "type": approval.get("type")},
                    workflow_run_id=workflow_run_id,
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"human_task_review reject handling failed: {e}")

        elif status == "rejected":
            if approval.get("type") == "social_campaign":
                try:
                    self._cancel_social_campaign(approval)
                except Exception as e:
                    log.warning(f"social_campaign reject cancel failed: {e}")
            if approval.get("type") == "routine_start":
                try:
                    from app.services.routines.service import RoutineService
                    RoutineService().decline(company_id, payload.get("routine_id"))
                except Exception as e:
                    log.warning(f"routine_start reject handling failed: {e}")
            if approval.get("type") == "inbound_reply":
                # Close the email off, or the drafting sweep sees a request with no draft
                # and writes another one - the founder turning a reply down and getting the
                # same reply back is the product arguing with them.
                try:
                    from app.services.inbox.inbound_reply_service import mark_rejected

                    mark_rejected(payload.get("email_id") or "", feedback)
                except Exception as e:
                    log.warning(f"inbound_reply reject handling failed: {e}")
            from app.services.content.design_feedback_service import record_from_approval
            record_from_approval(company_id, approval, "rejected", feedback)
            try:
                from app.services.memory.learning_service import LearningService
                LearningService().capture_approval_rejection(
                    company_id, approval, feedback,
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"rejection learning capture failed: {e}")
            if not via_slack:
                try:
                    from app.services.social.slack_service import notify
                    from app.core.config import SLACK_APPROVALS_CHANNEL
                    notify(company_id,
                           f":x: *Rejected:* {approval.get('title', 'request')}"
                           + (f" - {feedback[:120]}" if feedback else ""),
                           channel=SLACK_APPROVALS_CHANNEL)
                except Exception:
                    pass
            try:
                from app.services.company.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_reviewed",
                    f"Rejected: {approval.get('title', 'request')}",
                    actor_type="user",
                    actor_id=reviewer_id,
                    actor_name=reviewer_name,
                    entity_type="approval",
                    entity_id=approval_id,
                    payload={"status": status, "feedback": feedback, "type": approval.get("type")},
                    workflow_run_id=payload.get("workflow_run_id"),
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"approval reject audit failed: {e}")
            if workflow_run_id:
                try:
                    from app.services.workflow.workflow_service import WorkflowService
                    wf = WorkflowService()
                    wf.resume_from_approval(
                        approval, approved=False, feedback=feedback,
                    )
                    replan = wf.replan_after_rejection(
                        company_id, workflow_run_id, feedback,
                    )
                    if updated is not None:
                        updated["workflow_replan"] = replan
                        if replan:
                            payload["workflow_replan"] = replan
                            try:
                                self._approvals._db.table("approvals").update(
                                    {"payload": payload}
                                ).eq("id", approval_id).eq("company_id", company_id).execute()
                            except Exception as e:
                                log.warning(f"Could not persist replan on approval: {e}")
                except Exception as e:
                    log.error(f"Workflow reject/replan failed for {approval_id}: {e}")
                    if updated is not None:
                        updated["workflow_replan_error"] = str(e)[:200]

        return updated

    def _notify_chat_workflow_update(
        self,
        company_id: str,
        wf_run: dict | None,
        *,
        approved: bool,
    ) -> None:
        """Post workflow progress into the linked chat session after approval."""
        if not wf_run:
            return
        ctx = (wf_run.get("state") or {}).get("context") or {}
        session_id = ctx.get("chat_session_id")
        if not session_id:
            return
        try:
            from app.repositories.chat_repository import (
                ChatMessageRepository,
                ChatSessionRepository,
            )
            from app.services.workflow.workflow_service import WorkflowService

            wf = WorkflowService()
            run_id = wf_run.get("id")
            if run_id:
                wf_run = wf.get_run(company_id, run_id, include_audit=False) or wf_run

            sessions = ChatSessionRepository()
            if not sessions.belongs_to_company(session_id, company_id):
                return
            started = wf.workflow_started_payload(wf_run)
            status = wf_run.get("status") or ""
            if approved:
                if status == "waiting_approval":
                    content = "Approved - still one more gate before we continue."
                elif status in ("completed", "failed", "cancelled"):
                    content = f"Workflow finished with status: {status.replace('_', ' ')}."
                else:
                    content = "Approved - the team is continuing the workflow."
            else:
                content = "Rejected - the workflow was stopped."
            ChatMessageRepository().add(
                session_id,
                "assistant",
                content,
                metadata={"workflow_started": started},
            )
            sessions.touch(session_id)
        except Exception as e:
            log.warning(f"chat workflow notify failed: {e}")

    # ── Execution dispatcher (type -> handler) ────────────────────────────────

    def _execute_approved(self, approval: dict) -> dict:
        type_ = approval.get("type", "")
        payload = dict(approval.get("payload") or {})
        if approval.get("company_id"):
            payload["company_id"] = approval.get("company_id")
        # Which approval this is, so a post held for its slot can be found by the one
        # publisher that checks a person actually approved it - see _hold_until.
        if approval.get("id"):
            payload.setdefault("approval_id", approval.get("id"))
        try:
            if type_ == "workflow_gate":
                return {
                    "status": "workflow_resumed",
                    "workflow_run_id": payload.get("workflow_run_id"),
                }
            if type_ == "ads_campaign":
                return self._execute_ads_campaign(payload)
            if type_ == "ads_bid_change":
                return self._execute_bid_change(payload)
            if type_ == "ads_campaign_pause":
                return self._execute_ads_campaign_pause(payload)
            if type_ == "ads_budget_change":
                return self._execute_ads_budget_change(payload)
            if type_ == "ads_campaign_enable":
                return self._execute_ads_campaign_enable(payload)
            if type_ == "ads_keywords_added":
                return self._execute_ads_keywords_added(payload)
            if type_ == "agent_review":
                return {
                    "status": "agent_review_approved",
                    "message": "Human approved this agent action. The agent may proceed.",
                    "summary": payload.get("summary"),
                }
            if type_ == "human_task_review":
                return {
                    "status": "human_task_review_approved",
                    "task_id": payload.get("task_id"),
                    "workflow_run_id": payload.get("workflow_run_id"),
                }
            if type_ == "hiring_step_action":
                # Anything a candidate can see waits for a person. The step recorded what
                # it wanted; approving is what makes it happen.
                from app.services.hiring.automation import HiringAutomation

                return HiringAutomation().execute_approved(payload)
            if type_ == "social_post":
                return self._execute_social_post(payload)
            if type_ == "multi_channel_post":
                return self._execute_multi_channel_post(payload)
            if type_ == "social_campaign":
                return self._execute_social_campaign(payload, approval_id=approval.get("id"))
            if type_ == "email_campaign":
                return self._execute_email_campaign(payload)
            if type_ == "outreach_email":
                return self._execute_outreach_email({**payload, "approval_id": approval.get("id")})
            if type_ == "inbound_reply":
                return self._execute_inbound_reply(payload)
            if type_ == "chase_ack":
                return self._execute_chase_ack(payload)
            if type_ == "promise_reply":
                return self._execute_promise_reply(payload)
            if type_ == "scheduling_offer":
                return self._execute_scheduling_offer(payload)
            if type_ == "outreach_sequence":
                return self._execute_outreach_sequence(payload)
            if type_ == "blog_publish":
                return self._execute_blog_publish(payload)
            if type_ == "landing_page_publish":
                return self._execute_landing_page_publish(payload)
            if type_ == "routine_start":
                from app.services.routines.service import RoutineService
                return RoutineService().activate(payload["company_id"], payload.get("routine_id"))
            return {"status": "no_executor", "message": f"No executor wired for type '{type_}'."}
        except Exception as e:
            log.error(f"Approval execution failed [{type_}]: {e}")
            return {"status": "error", "message": str(e)}

    def _execute_bid_change(self, payload: dict) -> dict:
        """Apply approved keyword bids, one at a time, and report what Google ended up with.

        One at a time on purpose. A batch that half-succeeds is the worst outcome here -
        some keywords bidding at the new rate and some at the old, with a single "failed"
        to explain it - so each change stands or falls alone and every one of them is named
        in the result.

        The applied bid is read back rather than echoed. Google rounds bids to a billable
        unit, so the number the founder approved and the number now live can legitimately
        differ, and they are entitled to see the one that will actually be charged.
        """
        from app.services.analytics.ads_platform_service import _run_async
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        company_id = payload.get("company_id")
        campaign = payload.get("campaign_name") or ""
        changes = [c for c in (payload.get("changes") or []) if isinstance(c, dict)]
        # A single bid queued from chat (manage_keywords action=bid) used to carry only
        # `keyword` and `bid`, so approving it failed here with "nothing to apply".
        if not changes and payload.get("keyword") and payload.get("bid") is not None:
            changes = [{"keyword": payload["keyword"], "new_bid": payload["bid"]}]
        if not company_id or not changes:
            return {"status": "failed", "error": "nothing to apply"}

        svc = GoogleAdsApiService()
        applied, failed = [], []
        if payload.get("currency"):
            actual = _run_async(svc.account_currency(company_id))
            if actual != payload["currency"]:
                return {"status": "failed", "error": "The approved bid currency could not be verified; nothing changed"}
        for c in changes:
            out = _run_async(svc.set_keyword_bid(company_id, campaign, c.get("keyword"),
                                                 c.get("new_bid")))
            if out.get("success"):
                applied.append({"keyword": c.get("keyword"), "was": out.get("was"),
                                "now": out.get("bid"),
                                "verified": (out.get("verified") or {}).get("present") == 1})
            else:
                failed.append({"keyword": c.get("keyword"), "error": out.get("error")})

        status = ("bids_updated" if applied and not failed
                  else "partially_applied" if applied else "failed")
        result = {"status": status, "campaign": campaign, "currency": payload.get("currency"),
                  "applied": applied, "failed": failed,
                  "message": f"{len(applied)} of {len(changes)} bid(s) changed on "
                             f"'{campaign}'"}
        if failed:
            result["message"] += (f" - {len(failed)} could not be applied and are still at "
                                  "their old bid")
        log.info(f"ads_bid_change applied={len(applied)} failed={len(failed)} on {campaign}")
        return result

    def _execute_ads_campaign_pause(self, payload: dict) -> dict:
        """Pause a live Google Ads campaign after founder approval (Tier 2)."""
        from app.services.analytics.ads_platform_service import _run_async
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        company_id = payload.get("company_id")
        campaign = (payload.get("campaign_name") or "").strip()
        if not company_id or not campaign:
            return {"status": "failed", "error": "campaign_name required"}
        out = _run_async(GoogleAdsApiService().pause_campaign(company_id, campaign))
        if not out.get("success"):
            return {"status": "failed", "error": out.get("error"), "campaign": campaign}
        log.info(f"ads_campaign_pause applied on '{campaign}' verified={out.get('verified')}")
        return {
            "status": "campaign_paused",
            "campaign": campaign,
            "paused": out.get("paused"),
            "verified": out.get("verified"),
            "problem": out.get("problem"),
            "reason": payload.get("reason"),
        }

    def _execute_ads_campaign_enable(self, payload: dict) -> dict:
        """Switch on a paused Google Ads campaign after founder approval (Tier 3).

        Without this the enable card was approved and nothing happened: the campaign stayed
        paused while the card, Slack and Alex all read "approved".
        """
        from app.services.analytics.ads_platform_service import _run_async
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        company_id = payload.get("company_id")
        campaign = (payload.get("campaign_name") or "").strip()
        if not company_id or not campaign:
            return {"status": "failed", "error": "campaign_name required"}
        out = _run_async(GoogleAdsApiService().enable_campaign(company_id, campaign))
        if not out.get("success"):
            # Two paused campaigns matching the name: enabling either would be a guess.
            return {"status": "failed", "error": out.get("error"), "campaign": campaign,
                    "matches": out.get("matches")}
        log.info(f"ads_campaign_enable '{out.get('campaign')}' daily={out.get('daily_budget')}")
        return {
            "status": "campaign_enabled",
            "campaign": out.get("campaign") or campaign,
            "daily_budget": out.get("daily_budget"),
            "verified": out.get("verified"),
            "message": f"'{out.get('campaign') or campaign}' is live and spending"
                       + (f" up to {out.get('daily_budget')} a day" if out.get("daily_budget") else ""),
        }

    def _execute_ads_keywords_added(self, payload: dict) -> dict:
        """Add the approved keywords to a live Google Ads campaign."""
        from app.services.analytics.ads_platform_service import _run_async
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        company_id = payload.get("company_id")
        campaign = (payload.get("campaign_name") or "").strip()
        words = [str(w).strip() for w in (payload.get("keywords") or []) if str(w).strip()]
        if not company_id or not campaign or not words:
            return {"status": "failed", "error": "campaign_name and keywords required"}
        out = _run_async(GoogleAdsApiService().add_keywords(
            company_id, campaign, words, match_type=payload.get("match_type") or "PHRASE"))
        if not out.get("success"):
            return {"status": "failed", "error": out.get("error"), "campaign": campaign}
        log.info(f"ads_keywords_added {len(words)} on '{campaign}'")
        return {"status": "keywords_added", "campaign": out.get("campaign") or campaign,
                "added": out.get("added"), "keywords": out.get("keywords"),
                "match_type": out.get("match_type"),
                "verified": out.get("verified")}

    def _execute_ads_budget_change(self, payload: dict) -> dict:
        """Apply an approved daily budget change and verify the live figure."""
        from app.services.analytics.ads_platform_service import _run_async
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        company_id = payload.get("company_id")
        campaign = (payload.get("campaign_name") or "").strip()
        daily = payload.get("daily_budget")
        if not company_id or not campaign or daily is None:
            return {"status": "failed", "error": "campaign_name and daily_budget required"}
        out = _run_async(GoogleAdsApiService().set_campaign_budget(
            company_id, campaign_name=campaign, daily_budget=daily))
        if not out.get("success"):
            return {"status": "failed", "error": out.get("error"), "campaign": campaign}
        log.info(f"ads_budget_change '{campaign}' {out.get('was')} -> {out.get('daily_budget')}")
        return {
            "status": "budget_changed" if not out.get("unchanged") else "unchanged",
            "campaign": out.get("campaign") or campaign,
            "was": out.get("was"),
            "daily_budget": out.get("daily_budget"),
            "verified": out.get("verified"),
            "reason": payload.get("reason"),
        }

    def _execute_ads_campaign(self, payload: dict) -> dict:
        """Launch an approved paid campaign. Runs ONLY after human approval and a spend-cap
        check, then attempts the real launch through the connected ad platform via the same
        dynamic discovery path the social/email publishers use. Honest by construction: if
        the platform isn't connected, or doesn't expose a create-campaign action, or the API
        rejects it, it says so and hands back the plan to launch manually - it never claims a
        campaign is live that isn't, because that would be spending (or pretending to spend)
        real money on a lie."""
        platform = payload.get("platform") or "google_ads"
        budget = payload.get("budget")
        company_id = payload.get("company_id")
        objective = (payload.get("objective") or payload.get("goal") or "").strip()
        audience = (payload.get("audience") or "").strip()

        # 1. Spend guardrail - the hard cap on how much can go out unattended.
        if company_id and budget is not None:
            from app.services.company.guardrail_service import GuardrailService
            gsvc = GuardrailService()
            verdict = gsvc.check_paid_spend(company_id, budget,
                                            currency=payload.get("budget_currency"))
            if not verdict.get("allowed"):
                return {"status": "blocked", "error": verdict.get("reason"), "platform": platform}
            gsvc.log_paid_spend_approved(
                company_id, verdict.get("amount_inr"),
                {"platform": platform, "approval_id": payload.get("approval_id")},
            )

        # 2. Can't launch what isn't connected.
        from app.utils.provider_utils import is_provider_connected
        from app.repositories.integration_repository import IntegrationRepository
        if not (company_id and is_provider_connected(IntegrationRepository(), company_id, platform)):
            return {
                "status": "not_connected", "platform": platform, "budget": budget,
                "message": (f"{platform.replace('_',' ').title()} isn't connected, so I can't "
                            "launch this automatically. The plan is ready - connect it in "
                            "Integrations and I'll launch + monitor it, or set it up on the "
                            "platform yourself and I'll watch the spend."),
            }

        # 3a. Google Ads — create Search + RSA via our Ads API (Pipedream has no create).
        if (platform or "").lower() == "google_ads":
            return self._execute_google_ads_create(payload)

        # 3b. Other platforms — discovery (finds create-campaign when the connector exposes it).
        goal = (f"Create and launch a {platform.replace('_',' ')} advertising campaign. "
                f"Objective: {objective or 'drive results'}. Budget: {budget}. "
                f"Target audience: {audience or 'the core audience'}.")
        try:
            from app.services.integrations.integration_discovery_service import IntegrationDiscoveryService
            res = IntegrationDiscoveryService().run_for_goal(company_id, platform, goal)
        except Exception as e:
            log.error(f"[ads] launch failed: {e}")
            return {"status": "error", "platform": platform, "message": str(e)}

        if res.get("no_action"):
            return {
                "status": "launch_unavailable", "platform": platform, "budget": budget,
                "message": (f"{platform.replace('_',' ').title()} is connected, but it doesn't "
                            "expose a create-campaign action through the integration, so it "
                            "can't be launched from here. The full plan is ready - create the "
                            "campaign on the platform directly and I'll monitor it and "
                            "auto-pause it if it starts to bleed."),
            }
        if not res.get("success"):
            return {"status": "not_launched", "platform": platform, "budget": budget,
                    "error": res.get("error"),
                    "message": (f"Couldn't launch on {platform.replace('_',' ')}: "
                                f"{res.get('error') or 'the platform rejected it'}. The plan is "
                                "ready to launch manually.")}
        log.info(f"[ads] launched campaign on {platform}, budget={budget}")
        return {
            "status": "launched", "platform": platform, "budget": budget,
            "link": res.get("link"),
            "message": res.get("message") or f"Campaign launched on {platform.replace('_',' ')}.",
        }

    def _execute_google_ads_create(self, payload: dict) -> dict:
        """Build a real Search campaign in the connected Google Ads account."""
        import asyncio
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        company_id = payload.get("company_id")
        objective = (payload.get("objective") or payload.get("goal") or "").strip()
        from app.core.money import money
        from app.utils.money import parse_money
        budget, written_currency = parse_money(payload.get("budget"))
        currency = str(payload.get("budget_currency") or "").upper()
        period = (payload.get("budget_period") or "").lower()
        if written_currency and written_currency != currency:
            payload = {**payload, "budget_written_in": written_currency}
        if payload.get("budget_written_in"):
            return {
                "status": "not_launched", "platform": "google_ads", "budget": payload.get("budget"),
                "error": "budget_currency_mismatch",
                "message": (f"The budget on the card was written in {payload['budget_written_in']}, "
                            f"but this Google Ads account bills in {currency}. Nothing was "
                            f"created - restate the budget in {currency} and approve again."),
            }
        final_url = (payload.get("landing_url") or payload.get("final_url")
                     or payload.get("website") or "").strip()
        if not final_url and company_id:
            try:
                from app.repositories.company_repository import CompanyRepository
                co = CompanyRepository().find_one(id=company_id) or {}
                final_url = (co.get("website") or "").strip()
            except Exception:
                final_url = ""
        if final_url and not final_url.startswith(("http://", "https://")):
            final_url = "https://" + final_url

        if budget is None or budget <= 0:
            return {
                "status": "not_launched", "platform": "google_ads", "budget": payload.get("budget"),
                "error": "missing_budget",
                "message": ("Google Ads needs a budget before create. Set it on the approval "
                            "card and approve again."),
            }
        if period not in ("daily", "monthly"):
            return {"status": "not_launched", "error": "missing_budget_period",
                    "message": "Choose a daily or monthly budget on the card before creating."}
        if not currency:
            return {"status": "not_launched", "error": "missing_account_currency",
                    "message": "Refresh the campaign draft with the account's verified currency before creating."}
        daily = GoogleAdsApiService.daily_amount(budget, period)

        if not final_url:
            return {
                "status": "not_launched", "platform": "google_ads", "budget": budget,
                "error": "missing_landing_url",
                "message": ("Google Ads needs a landing page URL to create the campaign. "
                            "Add the company website in settings, or pass landing_url on the "
                            "approval, then approve again."),
            }

        # PAUSED by default so the objects exist in Google without immediate spend;
        # founder can enable in Ads UI. Pass status=ENABLED in payload to go live now.
        want_status = (payload.get("status") or "PAUSED").upper()
        if want_status not in ("PAUSED", "ENABLED"):
            want_status = "PAUSED"

        async def _go():
            # WHICH KIND OF CAMPAIGN was approved. Search and Performance Max are built
            # completely differently - ad groups and keywords against asset groups and
            # pictures - so the type is a fork here, not a field passed through.
            svc = GoogleAdsApiService()
            kind = (payload.get("campaign_type") or "search").lower()
            checks = await svc.preflight(
                company_id, name=(payload.get("campaign_name") or objective or ""),
                daily_budget=daily, final_url=final_url, budget_currency=currency,
                **{key: payload[key] for key in (
                    "campaign_type", "locations", "targeting", "language", "bidding_strategy",
                    "target_cpa", "headlines", "descriptions", "keywords", "ad_groups",
                    "sitelinks", "callouts", "lead_form", "site_images", "long_headline",
                    "business_name") if payload.get(key) is not None})
            if not checks.get("ready"):
                return {"success": False, "error": "; ".join(checks.get("errors") or ["Campaign validation could not complete"])}
            if kind == "display":
                return await svc.create_display_campaign(
                    company_id,
                    name=(payload.get("campaign_name") or objective or "")[:120],
                    daily_budget=daily, final_url=final_url,
                    site_images=payload.get("site_images") if isinstance(payload.get("site_images"), dict) else None,
                    headlines=payload.get("headlines") if isinstance(payload.get("headlines"), list) else None,
                    long_headline=(payload.get("long_headline") or ""),
                    descriptions=payload.get("descriptions") if isinstance(payload.get("descriptions"), list) else None,
                    business_name=(payload.get("business_name") or ""),
                    locations=payload.get("locations") if isinstance(payload.get("locations"), list) else None,
                    targeting=(payload.get("targeting") or ""),
                    language=(payload.get("language") or "en"),
                    bidding_strategy=(payload.get("bidding_strategy") or "maximize_clicks"),
                    target_cpa=payload.get("target_cpa"),
                    status=want_status,
                )
            if kind in ("pmax", "performance_max", "performance max"):
                return await svc.create_pmax_campaign(
                    company_id,
                    name=(payload.get("campaign_name") or objective or "")[:120],
                    daily_budget=daily, final_url=final_url,
                    site_images=payload.get("site_images") if isinstance(payload.get("site_images"), dict) else None,
                    sitelinks=payload.get("sitelinks") if isinstance(payload.get("sitelinks"), list) else None,
                    callouts=payload.get("callouts") if isinstance(payload.get("callouts"), list) else None,
                    headlines=payload.get("headlines") if isinstance(payload.get("headlines"), list) else None,
                    long_headline=(payload.get("long_headline") or ""),
                    descriptions=payload.get("descriptions") if isinstance(payload.get("descriptions"), list) else None,
                    business_name=(payload.get("business_name") or ""),
                    locations=payload.get("locations") if isinstance(payload.get("locations"), list) else None,
                    targeting=(payload.get("targeting") or ""),
                    language=(payload.get("language") or "en"),
                    bidding_strategy=(payload.get("bidding_strategy") or "maximize_conversions"),
                    target_cpa=payload.get("target_cpa"),
                    status=want_status,
                )
            return await svc.create_search_campaign(
                company_id,
                # No "Agentra Search" fallback: that name went into the CUSTOMER's account.
                # An unnamed campaign is refused downstream, which is the right outcome.
                name=(payload.get("campaign_name") or objective or "")[:120],
                daily_budget=daily,
                final_url=final_url,
                ad_groups=payload.get("ad_groups") if isinstance(payload.get("ad_groups"), list) else None,
                sitelinks=payload.get("sitelinks") if isinstance(payload.get("sitelinks"), list) else None,
                callouts=payload.get("callouts") if isinstance(payload.get("callouts"), list) else None,
                lead_form=payload.get("lead_form") if isinstance(payload.get("lead_form"), dict) else None,
                site_images=payload.get("site_images") if isinstance(payload.get("site_images"), dict) else None,
                business_name=(payload.get("business_name") or ""),
                objective=objective,
                audience=(payload.get("audience") or ""),
                creative_angle=(payload.get("creative_angle") or ""),
                targeting=(payload.get("targeting") or ""),
                # The places the founder approved, carried as a list. Without this the
                # approval could say "India" and the campaign would still serve worldwide:
                # `targeting` is free text, and free text was what got dropped.
                locations=payload.get("locations") if isinstance(payload.get("locations"), list) else None,
                language=(payload.get("language") or "en"),
                bidding_strategy=(payload.get("bidding_strategy") or "manual_cpc"),
                target_cpa=payload.get("target_cpa"),
                headlines=payload.get("headlines") if isinstance(payload.get("headlines"), list) else None,
                descriptions=payload.get("descriptions") if isinstance(payload.get("descriptions"), list) else None,
                keywords=payload.get("keywords") if isinstance(payload.get("keywords"), list) else None,
                status=want_status,
            )

        try:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                res = asyncio.run(_go())
            else:
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    res = pool.submit(asyncio.run, _go()).result()
        except Exception as e:
            log.error(f"[ads] google create failed: {e}")
            return {"status": "error", "platform": "google_ads", "message": str(e)[:300]}

        if not res.get("success"):
            return {
                "status": "not_launched", "platform": "google_ads", "budget": budget,
                "error": res.get("error"),
                "message": (f"Couldn't create the Google Ads campaign: "
                            f"{res.get('error') or 'Google rejected it'}. "
                            "The plan is ready to build manually in Google Ads."),
            }

        # Sync local campaigns row: attach Google campaign id if Parker already queued one.
        try:
            from app.repositories.campaign_repository import CampaignRepository
            crepo = CampaignRepository()
            name = res.get("campaign_name") or (objective or "google ads")[:80]
            existing = crepo.find_by_name(company_id, name) if company_id else None
            if existing and res.get("campaign_id"):
                crepo.set_external_ref(existing["id"], company_id, str(res["campaign_id"]))
                if payload.get("guardrails"):
                    crepo.set_guardrails(existing["id"], company_id, payload["guardrails"])
                if want_status != "ENABLED":
                    crepo.pause(existing["id"], company_id, "Created paused in Google Ads")
            elif company_id:
                crepo.create(
                    company_id,
                    name=name,
                    platform="google_ads",
                    objective=objective,
                    budget=budget,
                    guardrails=payload.get("guardrails") or {},
                    department_id=payload.get("department_id"),
                    status="active" if want_status == "ENABLED" else "paused",
                    created_by=payload.get("requested_by") or "approval",
                    external_ref=str(res["campaign_id"]) if res.get("campaign_id") else None,
                )
        except Exception as e:
            log.debug(f"[ads] local campaign row skip: {e}")

        log.info(f"[ads] google campaign created id={res.get('campaign_id')} "
                 f"status={res.get('status')}")
        return {
            "status": "launched" if want_status == "ENABLED" else "created",
            "platform": "google_ads",
            "budget": budget,
            "budget_currency": currency or None,
            "budget_period": period,
            "daily_budget": f"{money(daily, currency)}/day",
            "campaign_id": res.get("campaign_id"),
            "campaign_name": res.get("campaign_name"),
            "customer_id": res.get("customer_id"),
            "ads_status": res.get("status"),
            "ad_groups": res.get("ad_groups"),
            "sitelinks": res.get("sitelinks"),
            "callouts": res.get("callouts"),
            "lead_form": res.get("lead_form"),
            "images_used": res.get("images_used"),
            "message": res.get("message"),
        }

    # A personal-profile post action per platform. The generic discovery LLM sometimes
    # picks the ORGANISATION variant (which needs a company page id and posts nowhere the
    # user sees) - so for a personal post we call the personal action directly.
    # Instagram has NO text-only post: caption + a Meta-fetchable image_url are required.
    # Measured live: approving an IG post ran discovery with copy only, Alex said
    # "Marketing is moving forward", and nothing published.
    # Each props fn: (copy, *, image_url="") -> dict
    _PERSONAL_POST_ACTIONS = {
        "linkedin": ("linkedin-create-text-post-user",
                     lambda copy, **_: {"commentary": copy, "visibility": "PUBLIC"}),
        "instagram": ("instagram-create-photo-post",
                      lambda copy, **kw: {
                          "caption": copy, "imageUrl": kw.get("image_url") or "",
                      }),
        "facebook": ("facebook_pages-create-post",
                     lambda copy, **kw: (
                         {"message": copy, "imageUrl": kw["image_url"]}
                         if kw.get("image_url") else {"message": copy}
                     )),
    }

    #: Every one of these tools REQUIRES an identity, and none of them defaults it. Read
    #: from the live schemas rather than assumed:
    #:   LINKEDIN_CREATE_LINKED_IN_POST  required: author, commentary
    #:   FACEBOOK_CREATE_POST            required: page_id, message
    #:   INSTAGRAM_POST_IG_USER_MEDIA    required: ig_user_id
    #: Sending the copy without the identity is rejected outright, which is why nothing
    #: has ever published on any of the three - and why the failure looked like a platform
    #: problem rather than a missing field.
    _POST_IDENTITY_FIELD = {
        "linkedin": "author",
        "facebook": "page_id",
        "instagram": "ig_user_id",
    }

    def _post_identity(self, company_id: str, platform: str, payload: dict) -> str:
        """Who publishes: the post's own choice, else what the workspace settled on.

        The post wins because one connection can speak for several identities - a brand
        page and a product page are two authors on one LinkedIn login, not two logins -
        so pinning it to the workspace would make the second unreachable.
        """
        chosen = (payload.get("organization_urn") or payload.get("page_id")
                  or payload.get("ig_user_id") or "").strip()
        if chosen:
            return chosen
        if platform == "linkedin":
            from app.services.social.linkedin_pages import author_urn
            return author_urn(company_id) or ""
        # Facebook and Instagram have no discovery path yet, so there is nothing to fall
        # back to. Returning "" makes the caller say which field is missing instead of
        # sending a request the platform will reject for a reason nobody can read.
        from app.repositories.integration_repository import IntegrationRepository
        row = IntegrationRepository().get_by_company_and_provider(company_id, platform) or {}
        config = row.get("config") or {}
        return str(config.get("page_id") or config.get("ig_user_id") or "").strip()

    def _stage_social_image(self, company_id: str, payload: dict) -> tuple[str | None, str | None]:
        """Fresh signed URL for Meta/FB to fetch, or (None, error)."""
        image_url = (payload.get("image_url") or "").strip()
        asset_id = (payload.get("asset_id") or "").strip()
        if asset_id:
            try:
                from app.services.content.social_media_upload import publishable_url
                staged = publishable_url(company_id, asset_id)
                if staged.get("ok") and staged.get("url"):
                    return staged["url"], None
                return None, staged.get("error") or "could not stage image"
            except Exception as e:
                return None, str(e)[:140]
        if image_url:
            return image_url, None
        return None, None

    def _execute_multi_channel_post(self, payload: dict) -> dict:
        """One piece of content, every channel it was written for, one decision.

        Previously a single "Feature Launch" produced three separate `social_post`
        approvals - linkedin, instagram, twitter - so the founder made the same call three
        times, and in the real queue they approved none of them. This carries the variants
        together.

        Per-channel outcomes are reported individually and a partial success stays a partial
        success: LinkedIn going live must not be reported as "posted everywhere", and one
        channel refusing must not discard the two that worked. Each variant reuses
        _execute_social_post, so an approved multi-channel publish and a single one cannot
        drift apart.
        """
        company_id = payload.get("company_id")
        variants = [v for v in (payload.get("variants") or []) if isinstance(v, dict)]
        if not company_id or not variants:
            return {"status": "error", "message": "missing company or variants"}

        results, live, failed = [], [], []
        for v in variants:
            platform = (v.get("platform") or "").strip().lower()
            res = self._execute_social_post({
                "company_id": company_id, "platform": platform,
                "post_copy": v.get("post_copy") or payload.get("post_copy") or "",
                "asset_id": v.get("asset_id") or payload.get("asset_id"),
                "image_url": v.get("image_url") or payload.get("image_url"),
                "calendar_item_id": v.get("calendar_item_id"),
            })
            ok = res.get("status") in ("published", "submitted_unverified", "success")
            (live if ok else failed).append(platform)
            results.append({"platform": platform, "status": res.get("status"),
                            "link": res.get("link"),
                            "error": res.get("error") or (None if ok else res.get("message"))})
            item_id = v.get("calendar_item_id")
            if item_id and ok:
                try:
                    # published_at is stamped by update_item when status becomes published.
                    from app.services.scheduling.calendar_service import CalendarService
                    CalendarService().update_item(company_id, item_id,
                                                  {"status": "published"})
                except Exception as e:
                    log.warning(f"[social] calendar not updated for {item_id}: {e}")

        if live and failed:
            status, message = "partially_published", (
                f"Published to {', '.join(live)}. Could NOT publish to {', '.join(failed)} - "
                f"see per-channel errors.")
        elif live:
            status, message = "published", f"Published to {', '.join(live)}."
        else:
            status, message = "not_published", (
                f"Could not publish to any channel ({', '.join(failed)}).")
        log.info(f"[social] multi-channel: {status} live={live} failed={failed}")
        return {"status": status, "message": message, "channels": results}

    def _execute_social_campaign(self, payload: dict, *, approval_id: str | None = None) -> dict:
        """One week (or any batch) of posts = one decision.

        Approving does NOT publish immediately. It marks every slot as scheduled and stamps
        campaign_approved so MarketingTick can publish each on its scheduled_at without
        raising another approval per day - the founder already said yes once.
        """
        company_id = payload.get("company_id")
        edits = payload.get("edited_inputs") or {}
        posts = [p for p in (edits.get("posts") or payload.get("posts") or [])
                 if isinstance(p, dict)]
        if not company_id or not posts:
            return {"status": "error", "message": "missing company or posts"}

        from datetime import datetime, timezone
        from app.services.scheduling.calendar_service import CalendarService
        cal = CalendarService()
        now = datetime.now(timezone.utc)
        scheduled, cancelled, asap = [], [], []

        for p in posts:
            platform = (p.get("platform") or "").strip().lower()
            copy = (p.get("post_copy") or "").strip()
            item_id = p.get("calendar_item_id")
            if not platform or not copy:
                cancelled.append({"platform": platform or "?", "reason": "missing copy"})
                continue
            if platform == "instagram" and not (p.get("asset_id") or "").strip():
                # Instagram has no text-only post - leave it out rather than schedule a
                # failure. The founder already saw the note when the campaign was packed.
                cancelled.append({"platform": "instagram", "reason": "needs image asset_id"})
                if item_id:
                    try:
                        cal.update_item(company_id, item_id, {
                            "status": "cancelled",
                            "metadata": {"campaign_skip": "instagram_needs_image"},
                        })
                    except Exception as e:
                        log.warning(f"[social_campaign] cancel skipped for {item_id}: {e}")
                continue

            sched_raw = (p.get("scheduled_at") or "").strip()
            when = None
            if sched_raw and sched_raw.lower() != "asap":
                try:
                    when = datetime.fromisoformat(sched_raw.replace("Z", "+00:00"))
                    if when.tzinfo is None:
                        # A bare time is on the company's clock, and compared bare against
                        # an aware "now" it raised outside any guard - one edited slot
                        # failed the whole Approve-all.
                        from zoneinfo import ZoneInfo
                        from app.services.company.company_clock import company_timezone
                        when = when.replace(tzinfo=ZoneInfo(company_timezone(company_id) or "UTC"))
                except Exception:
                    when = None
            publish_now = when is None or when <= now

            meta = {
                "campaign_approved": True,
                "approval_id": approval_id,
                "asset_id": (p.get("asset_id") or None),
                "campaign": payload.get("campaign"),
            }
            if item_id:
                try:
                    cal.update_item(company_id, item_id, {
                        "status": "scheduled",
                        "scheduled_at": (when or now).isoformat(),
                        "body": copy[:20000],
                        "platform": platform,
                        "approval_id": approval_id,
                        "metadata": meta,
                    })
                except Exception as e:
                    log.warning(f"[social_campaign] schedule failed for {item_id}: {e}")
                    cancelled.append({"platform": platform, "reason": str(e)[:120]})
                    continue
            else:
                try:
                    row = cal.create_item(company_id, {
                        "title": (payload.get("campaign") or f"{platform} post")[:500],
                        "content_type": "post",
                        "platform": platform,
                        "status": "scheduled",
                        "scheduled_at": (when or now).isoformat(),
                        "body": copy[:20000],
                        "approval_id": approval_id,
                        "metadata": meta,
                        "author_name": payload.get("drafted_by") or "Quinn",
                        "author_role": "social_media_manager",
                    })
                    item_id = (row or {}).get("id")
                except Exception as e:
                    log.warning(f"[social_campaign] create failed: {e}")
                    cancelled.append({"platform": platform, "reason": str(e)[:120]})
                    continue

            entry = {"platform": platform, "calendar_item_id": item_id,
                     "scheduled_at": (when or now).isoformat()}
            if publish_now:
                # Due now — publish in this same approval so "asap" slots do not wait
                # for the next tick heartbeat.
                pub = self._execute_social_post({
                    "company_id": company_id, "platform": platform, "post_copy": copy,
                    "asset_id": p.get("asset_id"),
                })
                entry["publish"] = pub.get("status")
                if pub.get("status") in ("published", "submitted_unverified", "success") and item_id:
                    try:
                        cal.update_item(company_id, item_id, {
                            "status": "published",
                            "metadata": {**meta, "published_by": "social_campaign_approve",
                                         "post_link": pub.get("link")},
                        })
                    except Exception:
                        pass
                asap.append(entry)
            else:
                scheduled.append(entry)

        msg_parts = []
        if scheduled:
            msg_parts.append(f"{len(scheduled)} post(s) scheduled on their dates")
        if asap:
            msg_parts.append(f"{len(asap)} post(s) publishing now")
        if cancelled:
            msg_parts.append(f"{len(cancelled)} skipped")
        status = "scheduled" if (scheduled or asap) else "error"
        log.info(f"[social_campaign] {status}: scheduled={len(scheduled)} asap={len(asap)} "
                 f"skipped={len(cancelled)}")
        return {
            "status": status,
            "message": "; ".join(msg_parts) or "nothing to schedule",
            "scheduled": scheduled,
            "published_now": asap,
            "skipped": cancelled,
        }

    def _cancel_social_campaign(self, approval: dict) -> None:
        """Rejecting the week cancels the drafts so they do not keep asking."""
        payload = approval.get("payload") or {}
        company_id = approval.get("company_id") or payload.get("company_id")
        posts = [p for p in (payload.get("posts") or []) if isinstance(p, dict)]
        if not company_id or not posts:
            return
        from app.services.scheduling.calendar_service import CalendarService
        cal = CalendarService()
        for p in posts:
            item_id = p.get("calendar_item_id")
            if not item_id:
                continue
            try:
                cal.update_item(company_id, item_id, {
                    "status": "cancelled",
                    "metadata": {"campaign_rejected": True,
                                 "approval_id": approval.get("id")},
                })
            except Exception as e:
                log.warning(f"[social_campaign] reject cancel failed for {item_id}: {e}")

    @staticmethod
    def _scheduled_for(payload: dict):
        """The future time this post was approved FOR, or None to publish now.

        "asap" and a time already past both mean now: a founder approving a slot that has
        slipped wants it out, not held for a moment that will never arrive.
        """
        raw = str(payload.get("scheduled_at") or "").strip()
        if not raw or raw.lower() in ("asap", "now", "immediately"):
            return None
        from datetime import datetime, timezone
        try:
            when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except Exception:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when if when > datetime.now(timezone.utc) else None

    def _hold_until(self, company_id: str, payload: dict, when) -> dict:
        """Mark the post approved and waiting for its slot, without publishing.

        DuePosts sends it, and DuePosts reads the calendar - so a held post has to HAVE a
        row there carrying this approval. When the row was never written (a calendar
        hiccup at scheduling time) the founder was told "it publishes at 09:00" about a
        post nothing would ever pick up; the row is written here instead. The row's own
        metadata is merged, not replaced: replacing it dropped the picture and the
        campaign the planner shows.
        """
        from app.services.scheduling.calendar_service import CalendarService
        cal = CalendarService()
        item_id = payload.get("calendar_item_id")
        if item_id:
            try:
                row = cal.get_item(company_id, item_id) or {}
                cal.update_item(company_id, item_id, {
                    "status": "scheduled",
                    "approval_id": payload.get("approval_id") or row.get("approval_id"),
                    "metadata": {**(row.get("metadata") or {}), "approved": True},
                })
            except Exception as e:
                log.warning(f"could not mark {item_id} approved-and-waiting: {e}")
        else:
            try:
                row = cal.create_item(company_id, {
                    "title": (payload.get("campaign") or f"{payload.get('platform') or 'Social'} post")[:500],
                    "content_type": "post",
                    "platform": payload.get("platform"),
                    "status": "scheduled",
                    "scheduled_at": when.isoformat(),
                    "body": payload.get("post_copy"),
                    "author_name": payload.get("requested_by"),
                    "metadata": {"asset_id": payload.get("asset_id"),
                                 "image_url": payload.get("image_url"), "approved": True},
                })
                item_id = (row or {}).get("id")
                if item_id and payload.get("approval_id"):
                    cal.update_item(company_id, item_id, {"approval_id": payload["approval_id"]})
            except Exception as e:
                log.warning(f"could not put the approved post on the calendar: {e}")
            if not item_id:
                # Nothing will pick it up later, so holding it would be a promise with
                # nothing behind it. Say so rather than claim a time.
                return {"status": "not_scheduled", "platform": payload.get("platform"),
                        "message": ("Approved, but it could not be put on the calendar for "
                                    f"{when.isoformat()}, so nothing would send it then. "
                                    "Schedule it again.")}
        return {
            "status": "scheduled",
            "publish_at": when.isoformat(),
            "calendar_item_id": item_id,
            "message": (
                f"Approved. It publishes at {when.isoformat()} - nothing goes out before "
                "then, and cancelling it in the planner stops it."),
        }

    def _execute_social_post(self, payload: dict) -> dict:
        """Publish an approved social post via the existing Pipedream integration (free,
        already connected) - never a paid aggregator. Honest by construction: a bare
        {"success": true} with no post URN is NOT treated as published, because LinkedIn
        connected without posting permission returns exactly that while nothing appears.
        """
        company_id = payload.get("company_id")
        platform = (payload.get("platform") or "").strip().lower()
        copy = (payload.get("post_copy") or "").strip()
        if not company_id or not platform or not copy:
            return {"status": "error", "message": "missing platform or post copy"}

        # A TIME WAS ASKED FOR, SO HONOUR IT. Approving used to publish immediately even
        # when the post was scheduled for next Tuesday - which made the schedule a label
        # rather than an instruction, and gave the founder no way to say "yes, but later".
        # Held posts are picked up by `due_posts` when their slot arrives, and a calendar
        # row cancelled before then never goes out at all.
        if not payload.get("publish_now"):
            when = self._scheduled_for(payload)
            if when:
                return self._hold_until(company_id, payload, when)

        if platform in ("twitter", "x"):
            # Our own X client, not an integrations backend - see XService. It uploads the
            # image itself from the asset file, so nothing is staged for a fetcher here.
            from app.services.social.x_service import XService
            res = XService().publish(company_id, copy,
                                     asset_id=(payload.get("asset_id") or "").strip())
            if not res.get("success"):
                return {"status": ("not_connected" if res.get("needs_reconnect")
                                   else "not_published"),
                        "platform": "twitter", "error": res.get("error"),
                        "message": res.get("error"),
                        "needs_reconnect": res.get("needs_reconnect", False)}
            item_id = payload.get("calendar_item_id")
            if item_id:
                try:
                    from app.services.scheduling.calendar_service import CalendarService
                    CalendarService().update_item(company_id, item_id, {"status": "published"})
                except Exception as e:
                    log.warning(f"[social] calendar not updated for {item_id}: {e}")
            return {"status": "published", "platform": "twitter",
                    "link": res.get("link"), "message": res.get("summary")}

        image_url, image_err = self._stage_social_image(company_id, payload)
        if platform == "instagram" and not image_url:
            return {
                "status": "error",
                "platform": platform,
                "message": (
                    "Instagram cannot publish without an image. "
                    + (image_err
                       or "No asset_id was on the approval - ask Jordan for a visual and re-queue.")
                ),
            }

        try:
            direct = self._PERSONAL_POST_ACTIONS.get(platform)
            if direct:
                import asyncio
                from app.services.integrations.integration_action_service import IntegrationActionService
                from app.utils.provider_utils import is_provider_connected
                from app.repositories.integration_repository import IntegrationRepository
                if not is_provider_connected(IntegrationRepository(), company_id, platform):
                    return {
                        "status": "not_connected", "platform": platform,
                        "message": (
                            f"{platform.replace('_', ' ').title()} isn't connected, so I "
                            "can't publish. Connect it in Integrations (with posting "
                            "permission), then approve again - or post this copy manually."
                        ),
                        "needs_reconnect": True,
                    }
                action_key, props_fn = direct
                props = props_fn(copy, image_url=image_url or "")
                # Whose name goes on it. Required by all three platforms, so an empty
                # answer is a refusal rather than a default - see _POST_IDENTITY_FIELD.
                field = self._POST_IDENTITY_FIELD.get(platform)
                if field:
                    identity = self._post_identity(company_id, platform, payload)
                    if not identity:
                        return {
                            "status": "not_published", "platform": platform,
                            "error": (
                                f"{platform.title()} needs to know who is posting "
                                f"(`{field}`) and nothing has told us. "
                                + ("Choose the page or profile to post from in "
                                   "Integrations." if platform == "linkedin" else
                                   "This platform has no page picker yet - the id has "
                                   "to be set on the integration before it can publish.")
                            ),
                        }
                    props[field] = identity
                res = asyncio.run(IntegrationActionService().execute(
                    company_id, platform, action_key, props))
                res.setdefault("link", None)
            else:
                from app.services.integrations.integration_discovery_service import IntegrationDiscoveryService
                goal = f"Publish this post to {platform}:\n\n{copy}"
                if image_url:
                    goal += f"\n\nImage URL (required media): {image_url}"
                res = IntegrationDiscoveryService().run_for_goal(
                    company_id, platform, goal=goal)
        except Exception as e:
            log.error(f"[social] publish failed: {e}")
            return {"status": "error", "message": str(e)}

        if not res.get("success"):
            return {"status": "not_published", "platform": platform,
                    "error": res.get("error") or "could not publish",
                    "needs_reconnect": res.get("needs_reconnect", False)}

        # Proof it actually posted: either a post URL/URN, or Pipedream's own confirmation
        # ($summary, e.g. "Successfully created a new Post as User"). Many post components
        # return the summary but no URN - that summary IS the confirmation. Only when there
        # is neither do we stay cautious rather than claim a publish that may not have run.
        link = res.get("link") or self._extract_post_url(res.get("data"))
        summary = res.get("summary")
        confirmed = bool(summary and any(
            w in summary.lower() for w in ("success", "created", "posted", "published")))
        if not link and not confirmed:
            log.warning(f"[social] {platform} action returned success but no proof")
            return {
                "status": "submitted_unverified", "platform": platform,
                "message": (f"Submitted to {platform}, but it returned no confirmation - I "
                            "can't confirm it went live. Check your profile; if it's not "
                            f"there, reconnect {platform.title()} granting POST permission."),
            }

        item_id = payload.get("calendar_item_id")
        if item_id:
            try:
                from app.services.scheduling.calendar_service import CalendarService
                CalendarService().update_item(
                    company_id, item_id, {"status": "published"})
            except Exception as e:
                log.warning(f"[social] calendar not updated for {item_id}: {e}")

        log.info(f"[social] published approved post to {platform}: {link or summary}")
        return {"status": "published", "platform": platform, "link": link,
                "message": summary or res.get("message")}
    @staticmethod
    def _extract_post_url(data) -> str | None:
        """A real post id/URN/URL out of a provider response, if present."""
        import re
        blob = str(data)
        m = re.search(r"urn:li:(?:share|ugcPost|activity):\d+", blob)
        if m:
            return m.group(0)
        m = re.search(r"https?://[^\s\"']+", blob)
        return m.group(0) if m else None

    def _execute_landing_page_publish(self, payload: dict) -> dict:
        """Take an approved landing page live so it can start capturing leads."""
        company_id = payload.get("company_id")
        page_id = payload.get("page_id")
        if not company_id or not page_id:
            return {"status": "error", "message": "page_id is required"}
        try:
            from app.repositories.landing_page_repository import LandingPageRepository
            repo = LandingPageRepository()
            if not repo.get_by_id(page_id, company_id):
                return {"status": "error", "message": "that draft no longer exists"}
            published = repo.publish(page_id, company_id)
            if not published:
                return {"status": "error", "message": "could not publish the page"}
        except Exception as e:
            log.error(f"[landing page] publish failed: {e}")
            return {"status": "error", "message": str(e)}

        slug = published.get("slug")
        log.info(f"[landing page] published /p/{slug}")
        return {"status": "published", "slug": slug, "title": published.get("title"),
                "url_path": f"/p/{slug}", "message": f"Live at /p/{slug}."}

    def _execute_blog_publish(self, payload: dict) -> dict:
        """Take an approved draft live on the site."""
        company_id = payload.get("company_id")
        post_id = payload.get("post_id")
        if not company_id or not post_id:
            return {"status": "error", "message": "post_id is required"}
        try:
            from app.repositories.blog_repository import BlogRepository
            repo = BlogRepository()
            post = repo.get_by_id(post_id, company_id)
            if not post:
                return {"status": "error", "message": "that draft no longer exists"}
            published = repo.publish(post_id, company_id)
            if not published:
                return {"status": "error", "message": "could not publish the draft"}
        except Exception as e:
            log.error(f"[blog] publish failed: {e}")
            return {"status": "error", "message": str(e)}

        slug = published.get("slug")
        log.info(f"[blog] published /blog/{slug}")
        return {"status": "published", "slug": slug, "title": published.get("title"),
                "url_path": f"/blog/{slug}",
                "message": f"Live at /blog/{slug}."}

    @staticmethod
    def _outreach_lead(company_id: str, lead_id: str | None, to: str) -> tuple[dict | None, str | None]:
        """Re-read suppression at execution, including approvals drafted before an opt-out."""
        from app.repositories.lead_repository import LeadRepository

        try:
            query = LeadRepository()._db.table("leads").select("*").eq("company_id", company_id)
            query = query.eq("id", lead_id) if lead_id else query.ilike("email", to)
            rows = query.limit(1).execute().data or []
        except Exception:
            return None, "Lead status could not be checked; nothing was sent."
        lead = rows[0] if rows else None
        if lead_id and not lead:
            return None, "The lead is unavailable in this workspace; nothing was sent."
        if lead and str(lead.get("email") or "").strip().lower() != to.lower():
            return lead, "The recipient no longer matches the lead; prepare a new approval."
        if lead and (lead.get("do_not_contact") or lead.get("email_verified") is False
                     or lead.get("status") in ("won", "converted", "lost", "disqualified")):
            return lead, "This lead is suppressed, closed or undeliverable; nothing was sent."
        return lead, None

    def _execute_outreach_sequence(self, payload: dict) -> dict:
        """Hand an approved person to the cold-email platform's campaign.

        The platform sends, paces and follows up from here - which is the point: warmup
        and inbox rotation are what keep mail out of spam, and neither is something to
        reimplement.
        """
        company_id = payload.get("company_id")
        provider = (payload.get("provider") or "").strip().lower()
        campaign_id = (payload.get("campaign_id") or "").strip()
        to = (payload.get("to") or "").strip()
        if not company_id or not provider or not to or not campaign_id:
            return {"status": "error",
                    "message": "provider, recipient and campaign id are all required"}

        lead, refusal = self._outreach_lead(company_id, payload.get("lead_id"), to)
        if refusal:
            return {"status": "not_added", "message": refusal}

        try:
            from app.services.outreach.outreach_send_service import OutreachSendService
            import asyncio
            result = asyncio.run(OutreachSendService().push_to_sequence(
                company_id, provider,
                {"email": to, "name": payload.get("name"),
                 "company_name": payload.get("company_name")},
                campaign_id,
            ))
        except Exception as e:
            log.error(f"[outreach] sequence push failed: {e}")
            return {"status": "error", "message": str(e)}

        if not result.get("success"):
            return {"status": "not_added", "to": to, "provider": provider,
                    "error": result.get("error"),
                    "message": f"Approved, but the push failed: {result.get('error')}"}

        # Enrollment is not delivery. The provider's SENT event moves the pipeline.
        return {"status": "added_to_campaign", "to": to, "provider": provider,
                "campaign_id": campaign_id, "message": result.get("message")}

    def _execute_outreach_email(self, payload: dict) -> dict:
        """Execute one authorized message, from an approval or a durable Sales claim."""
        company_id = payload.get("company_id")
        to = (payload.get("to") or "").strip()
        subject = (payload.get("subject") or "").strip()
        body = (payload.get("body") or "").strip()
        if not company_id or not to or not subject or not body:
            return {"status": "error", "message": "recipient, subject and body are all required"}

        lead, refusal = self._outreach_lead(company_id, payload.get("lead_id"), to)
        if refusal:
            return {"status": "not_sent", "message": refusal}

        provider = (payload.get("provider") or "gmail").strip().lower()
        try:
            from app.services.integrations.integration_action_service import IntegrationActionService
            import asyncio
            action, props = (self._inbound_send_call(
                company_id, payload, to, subject, body, payload.get("sender_email") or "")
                if payload.get("thread_id") else
                (f"{provider}-send-email", {"to": to, "subject": subject, "body": body,
                 "bodyType": "plain", **({"from_address": payload["sender_email"]}
                                         if payload.get("sender_email") else {})}))
            result = asyncio.run(IntegrationActionService().execute(
                company_id, provider, action, props,
                **({"account_ref": payload["account_ref"]} if "account_ref" in payload else {}),
            ))
        except Exception as e:
            log.error(f"[outreach] send failed: {e}")
            return {"status": "error", "message": str(e)}

        if not result.get("success"):
            return {"status": "not_sent", "to": to, "provider": provider,
                    "error": result.get("error"),
                    "message": f"Approved, but the send failed: {result.get('error')}"}

        warnings = []
        if lead:
            try:
                from app.repositories.conversation_repository import (
                    ConversationRepository, MessageRepository, OUTBOUND)
                from app.repositories.lead_repository import LeadRepository
                conversations = ConversationRepository()
                convo = conversations.for_lead(company_id, lead["id"], assigned_agent="outreach_specialist")
                message = MessageRepository().record(
                    company_id, lead_id=lead["id"], direction=OUTBOUND, subject=subject, body=body,
                    conversation_id=(convo or {}).get("id"), provider=provider,
                    provider_message_id=(f"delivery:{payload['delivery_id']}" if payload.get("delivery_id")
                                         else f"approval:{payload['approval_id']}"
                                         if payload.get("approval_id") else None))
                if not message:
                    warnings.append("Delivery succeeded, but its message record could not be confirmed.")
                if convo and not conversations.touch(convo["id"], company_id, direction=OUTBOUND):
                    warnings.append("Delivery succeeded, but the conversation could not be updated.")
                repo = LeadRepository()
                if not repo.update(lead["id"], company_id, {
                        "last_touch_at": datetime.now(timezone.utc).isoformat()}):
                    warnings.append("Delivery succeeded, but the lead's last touch could not be saved.")
                # A follow-up to a meeting/proposal must not move it back to contacted.
                from app.repositories.lead_repository import STAGE_ORDER
                if STAGE_ORDER.get(lead.get("status") or "new", 0) < STAGE_ORDER["contacted"]:
                    moved = repo.advance_stage(lead["id"], company_id, "contacted",
                                               by="outreach_specialist", note=subject[:120],
                                               delivery_message_id=(message or {}).get("id"))
                    if not moved.get("ok"):
                        warnings.append("Delivery succeeded; pipeline unchanged: " + str(moved.get("reason")))
            except Exception as e:
                log.warning(f"[outreach] delivery not fully recorded: {e}")
                warnings.append("Delivery succeeded, but tracking failed; check Sent mail before retrying.")
        log.info(f"[outreach] sent to {to} via {provider}")
        receipt = result.get("data") if isinstance(result.get("data"), dict) else {}
        return {"status": "sent", "to": to, "provider": provider,
                "message": f"Sent to {to}.", "tracking_warnings": warnings,
                "message_id": receipt.get("id") or receipt.get("messageId"),
                "thread_id": receipt.get("threadId") or receipt.get("thread_id")}

    def _execute_scheduling_offer(self, payload: dict) -> dict:
        """Release an offer the founder held back, and only then call it offered.

        The row stays `pending_send` until this runs. That ordering is the point: a
        conversation marked `offered` while its message sits in an approval queue has the
        reply matcher hunting for answers to a question nobody has been asked.
        """
        result = self._execute_chase_ack(payload)          # same send, same threading
        if result.get("status") != "sent":
            return result
        rid = str(payload.get("scheduling_request_id") or "").strip()
        if rid:
            try:
                from app.repositories.scheduling_request_repository import (
                    SchedulingRequestRepository,
                )

                SchedulingRequestRepository().mark_sent(rid)
            except Exception as e:
                # Sent but not recorded: the contact has it and we will not chase the row
                # again for it. Logged loudly because the two sides now disagree.
                log.error(f"[scheduling] offer sent but row {rid} not marked: {e}")
        return result

    def _execute_chase_ack(self, payload: dict) -> dict:
        """Send the acknowledgment the founder just approved.

        Threaded when we know the conversation, because that is where it belongs: a
        separate email apologising for a delay, unconnected to what they wrote, is a second
        thing for them to work out.

        THE ADDRESS IS NOT RE-DECIDED HERE, for the reason `_execute_inbound_reply` spells
        out at length: the account was settled when the draft was raised and travels on the
        payload, so what goes out comes from the mailbox they were shown.
        """
        return self._send_from_mailbox(payload, label="chase")

    def _send_from_mailbox(self, payload: dict, *, label: str) -> dict:
        """One approved plain-text email, from the mailbox named on the payload.

        Threaded when the conversation is known, because that is where it belongs: a
        separate email, unconnected to what they wrote, is a second thing for them to work
        out. Shared by every approval that sends a person-to-person message this way.
        """
        company_id = payload.get("company_id")
        to = (payload.get("to") or "").strip()
        body = (payload.get("body") or "").strip()
        if not company_id or not to or not body:
            return {"status": "error", "message": "recipient and body are both required"}

        thread_id = str(payload.get("thread_id") or "").strip()
        if thread_id:
            action, props = "email.reply_to_thread", {
                "thread_id": thread_id, "recipient_email": to,
                "message_body": body, "is_html": False}
        else:
            action, props = "gmail-send-email", {
                "to": to, "subject": payload.get("subject") or "Following up",
                "body": body}

        try:
            import asyncio

            from app.services.integrations.integration_action_service import IntegrationActionService

            result = asyncio.run(IntegrationActionService().execute(
                company_id, "gmail", action, props,
                account_ref=payload.get("reply_account_ref") or None))
        except Exception as e:
            log.error(f"[{label}] send failed: {e}")
            return {"status": "error", "message": str(e)}

        if not result.get("success"):
            # Reported as not sent, never as sent. They approved it, so they will assume
            # it went unless told otherwise - and nobody goes looking for a silent failure.
            return {"status": "not_sent", "to": to, "error": result.get("error"),
                    "needs_reconnect": result.get("needs_reconnect", False),
                    "message": f"Approved, but it did not send: {result.get('error')}"}

        log.info(f"[{label}] sent to {to} from "
                 f"{payload.get('reply_from') or 'the connected account'}")
        return {"status": "sent", "to": to,
                "message": f"Sent to {to}."}

    def _execute_promise_reply(self, payload: dict) -> dict:
        """Send the email that keeps a promise the founder made, now that they approved it.

        The same send as a chase acknowledgment, through `_send_from_mailbox`: threaded
        when the promise was made on a thread, from the mailbox it was made from. That
        mailbox was settled when the approval was raised and travels on the payload; `None`
        there means it could not be told, and this refuses rather than sending from
        whichever account is primary.

        Only a real send closes the promise. A failed send leaves it open and says so.
        """
        if payload.get("reply_account_ref") is None:
            return {"status": "not_sent", "to": payload.get("to"),
                    "error": "no sending mailbox settled",
                    "message": ("I don't know which of your mailboxes this promise was made "
                                "from, so I haven't sent it.")}
        if not (payload.get("subject") or "").strip() and not payload.get("thread_id"):
            return {"status": "error", "message": "a subject is required for a new email"}
        result = self._send_from_mailbox(payload, label="promise reply")
        if result.get("status") == "sent" and payload.get("commitment_id"):
            try:
                from app.repositories.commitment_repository import CommitmentRepository
                CommitmentRepository().resolve(payload["commitment_id"],
                                               payload.get("company_id"), "done")
            except Exception as e:
                # Sent is sent: the ledger lagging behind is recoverable, and the next
                # read of the sent folder settles it anyway.
                log.warning(f"[promise reply] sent, but could not close the promise: {e}")
        return result

    def _execute_inbound_reply(self, payload: dict) -> dict:
        """Send the approved reply to the customer who wrote in.

        This is the only code path in the product that can put an answer to a forwarded
        email on the wire, and it runs only after a person approved it. Everything before
        was reversible; this is not.

        THE ADDRESS IS NOT RE-DECIDED HERE. `reply_account_ref` was settled in step 5 and
        travels on the payload, so the account that sends is the one the founder was told
        about when they approved. Working it out again at send time means the answer can
        change between the approval and the send, and they would have approved something
        else. If that account is gone, this refuses rather than falling back to whichever
        Gmail happens to be primary - a reply from an address the customer never wrote to
        reads as a stranger answering, and it is already sent by the time anyone notices.

        A FAILED SEND IS REPORTED AS A FAILED SEND. The email row is marked `failed` with
        the reason, never `sent`. A customer email recorded as answered when nothing left
        is the one mistake in this whole flow that nobody would ever go looking for.
        """
        company_id = payload.get("company_id")
        email_id = (payload.get("email_id") or "").strip()
        to = (payload.get("to") or "").strip()
        subject = (payload.get("subject") or "").strip()
        body = (payload.get("body") or "").strip()
        if not company_id or not to or not subject or not body:
            return {"status": "error",
                    "message": "recipient, subject and body are all required"}

        account_ref = payload.get("reply_account_ref")
        reply_from = (payload.get("reply_from") or "").strip()
        if account_ref is None:
            # Approved before step 5 ran, or a payload built by hand. Refuse: the whole
            # point of the identity step is that nothing sends from a guessed address.
            self._record_inbound_send(email_id, False, "no reply address was settled")
            return {"status": "not_sent", "to": to,
                    "error": "no reply address settled",
                    "message": ("I don't know which of your addresses this may come from, "
                                "so I haven't sent it. Tell me which address to reply from "
                                "and I'll send it then.")}

        action, props = self._inbound_send_call(company_id, payload, to, subject, body,
                                                reply_from)
        try:
            from app.services.integrations.integration_action_service import IntegrationActionService
            import asyncio
            result = asyncio.run(IntegrationActionService().execute(
                company_id, "gmail", action, props, account_ref=account_ref,
            ))
        except Exception as e:
            log.error(f"[inbound reply] send failed: {e}")
            self._record_inbound_send(email_id, False, str(e))
            return {"status": "error", "message": str(e)}

        if not result.get("success"):
            self._record_inbound_send(email_id, False, result.get("error"))
            return {"status": "not_sent", "to": to, "from": reply_from,
                    "error": result.get("error"),
                    "needs_reconnect": result.get("needs_reconnect", False),
                    "message": f"Approved, but the send failed: {result.get('error')}"}

        self._record_inbound_send(email_id, True)
        log.info(f"[inbound reply] sent to {to} from {reply_from or 'the connected account'}")
        return {"status": "sent", "to": to, "from": reply_from,
                "message": f"Sent to {to}."}

    @staticmethod
    def _inbound_send_call(company_id: str, payload: dict, to: str, subject: str,
                           body: str, reply_from: str) -> tuple[str, dict]:
        """Which way this reply goes out, and with what.

        Gmail offers two, and neither can do the other's job:

            reply_to_thread   lands inside the customer's conversation. Takes no From
                              address - it sends as the account's primary, always.
            send              can send as a verified alias. Always starts a new message.

        So this is a real choice, and the rule is: the ADDRESS wins. A reply from the wrong
        mailbox reads as a stranger answering, and no amount of correct threading repairs
        that - the customer does not recognise the sender. A reply outside the thread is
        merely untidy: it is plainly from the right person, about a subject they can see.

        Which means threading is taken only when it costs nothing - when the address the
        customer wrote to IS the account's primary, so both tools would send from the same
        place anyway. That is also the common case, and it becomes more common as
        `refresh_addresses` learns which address is primary.
        """
        thread_id = str(payload.get("thread_id") or "").strip()
        if thread_id and reply_from and reply_from.lower() == ApprovalService._primary_address(
                company_id).lower():
            return "email.reply_to_thread", {
                "thread_id": thread_id,
                "recipient_email": to,
                "message_body": body,
                "is_html": False,
            }
        if thread_id and reply_from:
            log.info(f"[inbound reply] not threading: must send as {reply_from}, which is "
                     f"not this account's primary")
        # Pipedream's own id rather than the `email.send` capability, because this is the
        # path a workspace on either backend takes and Composio translates the id for
        # itself. reply_to_thread above has no Pipedream equivalent, so it can only be a
        # capability - and saying so is how that workspace is told, instead of a 404.
        return "gmail-send-email", {
            "to": to, "subject": subject, "body": body, "bodyType": "plain",
            # The reason step 5 exists. Without it Gmail sends from the connected account's
            # primary, which is right only by luck: the customer wrote to info@ and would
            # get an answer from rahul@, with nothing anywhere saying so. Gmail requires the
            # alias to be verified under "Send mail as", so a wrong one fails at send -
            # loudly, which is the right way round.
            "from_address": reply_from,
        }

    @staticmethod
    def _primary_address(company_id: str) -> str:
        """The address this Gmail account sends as when nobody says otherwise.

        Recorded by ReplyIdentityService.refresh_addresses from Gmail's own send-as list.
        Empty when it has never been read - and empty deliberately fails the comparison
        above, so the reply goes out through the path that CAN set the address rather than
        through the one that assumes it.
        """
        try:
            from app.repositories.integration_repository import IntegrationRepository

            row = IntegrationRepository().get_by_company_and_provider(company_id, "gmail")
            return str(((row or {}).get("config") or {}).get("primary_address") or "")
        except Exception as e:
            log.warning(f"[inbound reply] could not read the primary address: {e}")
            return ""

    @staticmethod
    def _record_inbound_send(email_id: str, sent: bool, error: str | None = None) -> None:
        """Write the outcome back onto the forwarded email.

        Never raises: the send has already happened (or already failed), and an exception
        here would turn a recorded outcome into an unrecorded one without changing what
        the customer received.
        """
        if not email_id:
            return
        try:
            from app.services.inbox.inbound_reply_service import mark_sent

            mark_sent(email_id, sent=sent, error=error)
        except Exception as e:
            log.warning(f"[inbound reply] could not record the send for {email_id}: {e}")

    def _execute_email_campaign(self, payload: dict) -> dict:
        """Send an approved email via the connected provider (Gmail today, an ESP later),
        through the same Pipedream integration path - not a paid send service."""
        company_id = payload.get("company_id")
        esp = (payload.get("esp") or "gmail").strip().lower()
        subject = (payload.get("subject_line") or "").strip()
        segment = (payload.get("segment") or "").strip()
        if not company_id or not subject:
            return {"status": "error", "message": "missing subject"}
        # Gmail sends to a recipient, not a segment - so a true list blast needs a real
        # ESP (Mailchimp/SendGrid). Be honest about that rather than pretend a blast went.
        if esp in ("gmail", "google", "googlemail"):
            return {"status": "needs_esp", "esp": esp,
                    "message": ("Approved. Gmail can send individual emails, but a segment "
                                "blast needs an email platform (Mailchimp/SendGrid) "
                                "connected. Connect one to send to the whole list.")}
        try:
            from app.services.integrations.integration_discovery_service import IntegrationDiscoveryService
            # The goal used to carry the subject alone: no body, and no send time, so an
            # approved "Tuesday 10am" campaign would have gone out at approval, empty.
            body = (payload.get("body") or "").strip()
            if not body:
                return {"status": "needs_content", "esp": esp,
                        "message": "Approved, but this campaign has no email body, so nothing was sent."}
            send_at = (payload.get("send_at") or "").strip()
            timing = (f"Schedule it to send at {send_at} - do not send it now."
                      if send_at and send_at.upper() != "TBD" else "Send it now.")
            preview = (payload.get("preview_text") or "").strip()
            res = IntegrationDiscoveryService().run_for_goal(
                company_id, esp,
                goal=(f"Create an email campaign to the audience segment '{segment}'. "
                      f"Subject: {subject}\n"
                      + (f"Preview text: {preview}\n" if preview else "")
                      + f"Body:\n{body}\n\n{timing}"),
            )
        except Exception as e:
            log.error(f"[email] send failed: {e}")
            return {"status": "error", "message": str(e)}
        if not res.get("success"):
            return {"status": "not_sent", "esp": esp, "error": res.get("error")}
        return {"status": "scheduled" if timing.startswith("Schedule") else "sent",
                "esp": esp, "send_at": send_at or None, "message": res.get("message")}
