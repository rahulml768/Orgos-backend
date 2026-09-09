"""The one thing that keeps running, and the memory that stops it repeating itself.

Two gaps, and neither was capability.

NOTHING RAN. `app/workers/quinn_worker.py` is 35KB of exactly this loop, written for
systemd and started by nobody - measured, its heartbeat table has never had a row in it.
A second process does not fix "nobody starts it"; it IS the thing nobody starts. So this
is a heartbeat step, in the process that is already up, on the machine that is already
running it.

NOTHING REMEMBERED. Without a mark of what has already been handled, a watcher answers
the same tweet every cycle - forever, and more confidently each time, because each pass
looks exactly like the first. `quinn_monitor_targets.last_seen_id` already exists for
this; nothing was writing it.

WHAT THIS DOES NOT DO. It does not reply and it does not post. It notices, it records, and
it moves the mark - and it writes what it found into `quinn_worker_log` as a draft, where
the founder's existing approval path can pick it up. An unattended loop that can publish
is a different decision, and it is the founder's, not this file's.
"""
from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: How many new items one target may contribute in a single pass. A watcher that has been
#: off for a day comes back to a hundred tweets; drafting a reply to all of them is not
#: catching up, it is a flood with the founder's name on it.
MAX_PER_TARGET = 5

#: Read capabilities, in the order worth trying. Named per platform because that is how
#: the action map is keyed - see app/integrations/actions.py.
_READ = {
    "twitter": ("social.read_posts.twitter", "social.search_posts.twitter"),
    "linkedin": ("social.read_posts.linkedin",),
    "instagram": ("social.read_posts.instagram",),
    "facebook": ("social.read_posts.facebook",),
}


class WatchPass:
    """Poll every active monitor target once, and remember where each one got to."""

    def run_for_all_companies(self) -> dict:
        from app.db.client import supabase

        try:
            targets = (supabase.table("quinn_monitor_targets")
                       .select("id,company_id,platform,handle,keyword,monitor_type,"
                               "last_seen_id,x_user_id")
                       .eq("is_active", True)
                       .limit(500).execute().data) or []
        except Exception as e:
            log.warning(f"watch pass: could not read monitor targets: {e}")
            return {"targets": 0, "new": 0}

        if not targets:
            # Not an error and not worth a warning every half hour. Nobody has asked to
            # watch anything yet, which is the honest state of a feature with no UI.
            log.debug("watch pass: no active monitor targets")
            return {"targets": 0, "new": 0}

        found = 0
        for target in targets:
            try:
                found += self._one_target(target)
            except Exception as e:
                log.warning(f"watch target {str(target.get('id'))[:8]} failed: {e}")
        log.info(f"watch pass: {len(targets)} target(s), {found} new item(s)")
        return {"targets": len(targets), "new": found}

    # ── one target ──────────────────────────────────────────────────────────

    def _one_target(self, target: dict) -> int:
        fresh = self._fresh(target)
        if not fresh:
            return 0
        company_id = target.get("company_id")
        platform = self._platform_of(target)
        newest = str(fresh[0].get("id") or fresh[0].get("post_id") or "")
        for item in fresh:
            self._record(company_id, platform, target, item)
        # THE MARK MOVES EVEN WHEN THE BATCH WAS TRIMMED. Moving it only as far as what
        # was recorded means the items beyond MAX_PER_TARGET are seen again next pass and
        # trimmed again - the same backlog, forever, and the newest never reached.
        # Newest is fresh[0] of the untrimmed set we already sliced; _fresh returns the
        # slice and has already chosen newest before slicing.
        self._mark(target.get("id"), newest)
        return len(fresh)

    @staticmethod
    def _platform_of(target: dict) -> str:
        from app.utils.provider_utils import normalize_provider
        return normalize_provider(str(target.get("platform") or "twitter").strip()) or "twitter"

    def _fresh(self, target: dict) -> list[dict]:
        """Posts newer than the mark. Does not write a log row and does not move the mark.

        Heartbeat records the source post then marks. The Quinn worker drafts a reply
        from the same batch then marks. Sharing the read keeps LinkedIn/IG/FB on the
        same path as Twitter.
        """
        company_id = target.get("company_id")
        platform = self._platform_of(target)
        who = target.get("handle") or target.get("keyword") or ""
        if not company_id or not who:
            return []

        items = self._fetch(company_id, platform, target)
        if not items:
            return []

        # NEWER THAN THE MARK, AND ONLY THAT. Ids are returned newest first by every
        # provider here; the first one equal to the mark ends the batch, and everything
        # before it is what arrived since the last pass.
        last_seen = str(target.get("last_seen_id") or "")
        fresh: list[dict] = []
        for item in items:
            item_id = str(item.get("id") or item.get("post_id") or "").strip()
            if not item_id or item_id == last_seen:
                break
            fresh.append(item)
        if not fresh:
            return []
        return fresh[:MAX_PER_TARGET]

    def _fetch(self, company_id: str, platform: str, target: dict) -> list[dict]:
        """Whatever the platform will tell us about this handle or keyword.

        Returns [] on every failure. A watcher that raises takes the heartbeat step with
        it, and there is nothing here worth failing a tick over.
        """
        from app.utils.provider_utils import is_provider_connected
        from app.repositories.integration_repository import IntegrationRepository

        if not is_provider_connected(IntegrationRepository(), company_id, platform):
            log.debug(f"watch: {platform} not connected for {str(company_id)[:8]}")
            return []

        import asyncio

        from app.services.integrations.integration_action_service import (
            IntegrationActionService,
        )
        args = {"handle": target.get("handle") or "",
                "query": target.get("keyword") or "",
                "user_id": target.get("x_user_id") or "",
                "limit": MAX_PER_TARGET * 2}
        for capability in _READ.get(platform, ()):
            try:
                res = asyncio.run(IntegrationActionService().execute(
                    company_id, platform, capability, args)) or {}
            except Exception as e:
                log.debug(f"watch: {capability} failed: {e}")
                continue
            data = res.get("data") if isinstance(res, dict) else None
            if isinstance(data, list) and data:
                return [d for d in data if isinstance(d, dict)]
            if isinstance(data, dict) and isinstance(data.get("data"), list):
                return [d for d in data["data"] if isinstance(d, dict)]
        # NAMED, NOT SILENT. X currently has exactly one entry in the action map
        # (twitter-upload-media) and no read capability at all, so this is the branch it
        # takes even once the account is connected. A watcher that finds nothing and says
        # nothing is indistinguishable from a quiet week.
        log.info(f"watch: no read capability for {platform} - nothing to poll yet")
        return []

    def _record(self, company_id: str, platform: str, target: dict, item: dict) -> None:
        """Write what was found where the approval path can find it."""
        from app.db.client import supabase

        text = str(item.get("text") or item.get("content") or "").strip()[:2000]
        try:
            supabase.table("quinn_worker_log").insert({
                "company_id": company_id,
                "action_type": "monitor_reply",
                "platform": platform,
                "trigger": "monitor",
                "generated_text": text,
                "post_id": str(item.get("id") or item.get("post_id") or "") or None,
                # DRAFT, ALWAYS. Nothing in this file publishes; the row is a note that
                # something worth answering appeared.
                "status": "draft",
                "monitor_target_id": target.get("id"),
            }).execute()
        except Exception as e:
            log.warning(f"watch: could not log item for {str(company_id)[:8]}: {e}")

    def _mark(self, target_id, newest_id: str) -> None:
        from app.db.client import supabase

        if not target_id or not newest_id:
            return
        try:
            supabase.table("quinn_monitor_targets").update(
                {"last_seen_id": newest_id}).eq("id", target_id).execute()
        except Exception as e:
            log.warning(f"watch: could not move the mark on {str(target_id)[:8]}: {e}")
