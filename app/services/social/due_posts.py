"""Publish the posts whose slot has arrived, and nothing else.

The other half of scheduled publishing. `_execute_social_post` now holds an approved post
whose time is in the future; this is what lets that time mean something. It runs on the
same heartbeat as everything else, so a slot is accurate to within the tick rather than to
the minute - which is the right precision for a social post and the wrong one for almost
nothing.

THREE THINGS IT REFUSES TO DO, each of them a way this could quietly go wrong:

Publish twice. The row is claimed by moving it out of `scheduled` BEFORE the network call.
A tick that overlaps the previous one, or a process that restarts mid-publish, finds
nothing left to claim.

Publish something the founder stopped. `cancelled` and `paused` are checked at the moment
of sending, not at approval time - the whole point of a stop button is that it works after
the decision was made.

Publish something nobody approved. A calendar row alone is a plan. Only rows carrying an
approval that a person actually approved are eligible, so a draft sitting on the planner
stays a draft however long it sits there.

Publish what another publisher owns. `MarketingTick` has always sent the batch a founder
cleared with one Approve-all, and it holds the checks those need. A campaign row would
satisfy this pass too, so it is skipped here by name - two publishers agreeing about a row
is how one post goes out twice.
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: Per company per tick. A backlog drains over a few ticks rather than emptying into
#: someone's feed all at once, which is what a founder returning from a week off would
#: otherwise get.
MAX_PER_TICK = 5

#: Statuses that mean "do not send this", checked at publish time.
STOPPED = ("cancelled", "canceled", "paused", "published", "failed")


class DuePosts:
    """Approved, scheduled, and now due."""

    def run_for_company(self, company_id: str) -> dict:
        out: dict = {"published": [], "skipped": [], "failed": []}
        try:
            from app.db.client import supabase
        except Exception as e:
            log.warning(f"due posts unavailable: {e}")
            return out

        now = datetime.now(timezone.utc)
        try:
            rows = (supabase.table("marketing_calendar_items")
                    .select("*")
                    .eq("company_id", company_id)
                    .eq("status", "scheduled")
                    .not_.is_("approval_id", "null")
                    .lte("scheduled_at", now.isoformat())
                    .order("scheduled_at")
                    .limit(MAX_PER_TICK).execute()).data or []
        except Exception as e:
            log.warning(f"due post lookup failed for {company_id}: {e}")
            return out
        if not rows:
            return out

        from app.services.workflow.approval_service import ApprovalService
        svc = ApprovalService()

        for row in rows:
            item_id = row.get("id")

            # NOT OURS IF IT BELONGS TO A CAMPAIGN. An Approve-all covers a batch, and
            # MarketingTick has published those on their slots since before this existed -
            # it also carries the checks that matter for them: which platforms are
            # connected, and the workspace's auto-publish setting. A campaign row satisfies
            # both publishers' conditions, so without this line the same post goes out
            # twice, and the second one is the kind of bug a founder finds on their own
            # feed rather than in a log.
            if (row.get("metadata") or {}).get("campaign_approved"):
                out["skipped"].append({"id": item_id, "why": "campaign batch - MarketingTick owns it"})
                continue

            approval = self._approved(company_id, row.get("approval_id"))
            if not approval:
                # Approved is not the same as created. An approval still waiting, or
                # rejected, must never publish because its slot happened to arrive.
                out["skipped"].append({"id": item_id, "why": "not approved"})
                continue

            # Claim it first. Everything after this line can fail; nothing after it can
            # run twice.
            if not self._claim(company_id, item_id):
                out["skipped"].append({"id": item_id, "why": "already claimed"})
                continue

            payload = dict(approval.get("payload") or {})
            payload["publish_now"] = True          # the time has come; do not re-hold it
            payload.setdefault("company_id", company_id)
            payload.setdefault("platform", row.get("platform"))
            payload.setdefault("post_copy", row.get("body"))
            try:
                res = svc._execute_social_post(payload) or {}
            except Exception as e:
                log.warning(f"due post {item_id} failed to publish: {e}")
                res = {"status": "error", "message": str(e)[:200]}

            ok = str(res.get("status") or "").lower() in ("published", "ok", "success")
            self._finish(company_id, item_id, ok, res)
            if not ok:
                self._tell_founder(company_id, row, res)
            (out["published"] if ok else out["failed"]).append(
                {"id": item_id, "platform": row.get("platform"),
                 "result": str(res.get("message") or res.get("status"))[:160]})

        if out["published"] or out["failed"]:
            log.info(f"due posts {company_id[:8]}: {len(out['published'])} published, "
                     f"{len(out['failed'])} failed")
        return out

    # ── internals ────────────────────────────────────────────────────────────

    @staticmethod
    def _approved(company_id: str, approval_id) -> dict | None:
        if not approval_id:
            return None
        try:
            from app.db.client import supabase
            row = (supabase.table("approvals").select("*")
                   .eq("id", approval_id).eq("company_id", company_id)
                   .maybe_single().execute())
            data = (row.data if row else None) or {}
        except Exception as e:
            log.debug(f"approval read failed for {approval_id}: {e}")
            return None
        return data if str(data.get("status") or "").lower() == "approved" else None

    @staticmethod
    def _claim(company_id: str, item_id) -> bool:
        """Move it out of `scheduled` so no second tick can pick it up.

        Conditioned on the row STILL being scheduled, so a founder who cancelled it a
        second ago wins the race - the stop button has to beat the publisher, not the
        other way round.
        """
        try:
            from app.db.client import supabase
            res = (supabase.table("marketing_calendar_items")
                   .update({"status": "publishing"})
                   .eq("id", item_id).eq("company_id", company_id)
                   .eq("status", "scheduled").execute())
            return bool(res.data)
        except Exception as e:
            log.warning(f"could not claim {item_id}: {e}")
            return False

    @staticmethod
    def _finish(company_id: str, item_id, ok: bool, res: dict) -> None:
        try:
            from app.db.client import supabase
            supabase.table("marketing_calendar_items").update({
                "status": "published" if ok else "failed",
                "published_at": datetime.now(timezone.utc).isoformat() if ok else None,
            }).eq("id", item_id).eq("company_id", company_id).execute()
        except Exception as e:
            log.warning(f"could not close out {item_id}: {e}")

    @staticmethod
    def _tell_founder(company_id: str, row: dict, res: dict) -> None:
        """A post they approved for a time did not go out at that time - they hear why.

        The row turned `failed` and that was all: an expired X token or a duplicate the
        platform refused reached nobody, and the founder found out from their own feed.
        The reason goes on the row for the planner, and to them as an open ask from
        Marketing - the list the morning email and the briefing already read.
        """
        why = str(res.get("error") or res.get("message") or res.get("status") or "it was refused")[:300]
        plat = str(row.get("platform") or "social").replace("twitter", "X").title()
        try:
            from app.db.client import supabase
            supabase.table("marketing_calendar_items").update({
                "metadata": {**(row.get("metadata") or {}), "publish_error": why},
            }).eq("id", row.get("id")).eq("company_id", company_id).execute()
        except Exception as e:
            log.debug(f"publish error not kept on {row.get('id')}: {e}")
        try:
            from app.repositories.department_signal_repository import DepartmentSignalRepository
            reconnect = bool(res.get("needs_reconnect")) or res.get("status") == "not_connected"
            DepartmentSignalRepository().record({
                "company_id": company_id, "department": "Marketing", "kind": "POST_NOT_PUBLISHED",
                "subject_ids": [str(row.get("id"))], "decision": "escalate",
                "payload": {"platform": row.get("platform"), "scheduled_at": row.get("scheduled_at"),
                            "copy": str(row.get("body") or "")[:280], "error": why},
                "reason": (f"The {plat} post you approved for {str(row.get('scheduled_at') or '')[:16]} "
                           f"did not go out: {why}."
                           + (f" Reconnect {plat} in Integrations, then schedule it again."
                              if reconnect else " It can be scheduled again from the planner.")),
            })
        except Exception as e:
            log.warning(f"could not tell the founder post {row.get('id')} failed: {e}")

    def run_for_all_companies(self) -> dict:
        totals = {"published": 0, "failed": 0, "companies": 0}
        try:
            from app.repositories.company_repository import CompanyRepository
            companies = CompanyRepository().get_all() or []
        except Exception as e:
            log.warning(f"due posts: company list failed: {e}")
            return totals
        for c in companies:
            out = self.run_for_company(str(c.get("id")))
            if out["published"] or out["failed"]:
                totals["companies"] += 1
                totals["published"] += len(out["published"])
                totals["failed"] += len(out["failed"])
        return totals
