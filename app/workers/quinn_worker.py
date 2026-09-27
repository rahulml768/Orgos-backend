"""
Quinn Autonomous Worker
=======================
Background asyncio loop that runs Quinn (social_media_manager) autonomously
for every company that has social accounts connected and the worker enabled.

Three autonomous loops run concurrently per company, on every connected
platform (LinkedIn, Instagram, Facebook, Twitter/X, TikTok for drafts):

  1. SCHEDULED POSTING  — Fire configured slots. Quinn writes copy for THAT
                          platform and queues it for approval. Nothing is
                          Twitter-only; live publish waits on the founder.

  2. COMPETITOR / KEYWORD MONITOR — Watch targets on LinkedIn / IG / FB / X.
                          New posts become draft replies in the brand voice.

  3. ENGAGEMENT LOOP    — Comments (LinkedIn/IG/FB) + Instagram/Facebook DMs
                          + social leads. Same CommunityPass as the heartbeat.
                          LinkedIn has no messaging API; Twitter has no comment
                          read tool in the integrations map.

Architecture:
  - Per-company asyncio coroutines, gathered concurrently
  - State in Supabase (quinn_worker_log, quinn_monitor_targets, etc.)
  - draft_mode / approval before anything goes live
  - systemd-ready: run with `python -m app.workers.quinn_worker`

Start (dev):
    python -m app.workers.quinn_worker

Production (systemd):
    See service template at the bottom of this file.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from datetime import datetime, timezone, timedelta
from typing import Any

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# ─── Version ─────────────────────────────────────────────────────────────────
WORKER_VERSION = "1.0.0"

# ─── Poll intervals ───────────────────────────────────────────────────────────
GLOBAL_POLL_SEC     = 60    # How often the main loop fetches active companies
MONITOR_POLL_SEC    = 180   # How often competitor/keyword targets are polled
ENGAGEMENT_POLL_SEC = 300   # How often unread mentions are checked
SCHEDULE_CHECK_SEC  = 60    # How often we check if a time slot has fired


# ═════════════════════════════════════════════════════════════════════════════
# DATABASE HELPERS
# ═════════════════════════════════════════════════════════════════════════════

def _db():
    """Return Supabase client (lazy import so tests can mock it)."""
    from app.db.client import supabase
    return supabase


def get_active_companies() -> list[dict]:
    """
    Fetch companies that have Quinn worker enabled.
    We look for companies that have at least one active quinn_post_schedule
    OR at least one active quinn_monitor_target.
    """
    try:
        sb = _db()
        # Companies with a post schedule
        sched = (sb.table("quinn_post_schedule")
                   .select("company_id")
                   .eq("is_active", True)
                   .execute().data) or []
        # Companies with a monitor target
        monitor = (sb.table("quinn_monitor_targets")
                     .select("company_id")
                     .eq("is_active", True)
                     .execute().data) or []

        ids = {r["company_id"] for r in sched} | {r["company_id"] for r in monitor}
        if not ids:
            return []

        companies = (sb.table("companies")
                       .select("id, name")
                       .in_("id", list(ids))
                       .execute().data) or []
        return companies
    except Exception as exc:
        log.error("get_active_companies failed: %s", exc)
        return []


def get_post_schedules(company_id: str) -> list[dict]:
    """Fetch active post schedule slots for a company."""
    try:
        return (_db().table("quinn_post_schedule")
                     .select("*")
                     .eq("company_id", company_id)
                     .eq("is_active", True)
                     .execute().data) or []
    except Exception as exc:
        log.error("[%s] get_post_schedules error: %s", company_id[:8], exc)
        return []


def get_monitor_targets(company_id: str) -> list[dict]:
    """Fetch active monitor targets (handles + keywords) for a company."""
    try:
        return (_db().table("quinn_monitor_targets")
                     .select("*")
                     .eq("company_id", company_id)
                     .eq("is_active", True)
                     .execute().data) or []
    except Exception as exc:
        log.error("[%s] get_monitor_targets error: %s", company_id[:8], exc)
        return []


def update_monitor_last_seen(target_id: str, last_seen_id: str) -> None:
    try:
        _db().table("quinn_monitor_targets").update({
            "last_seen_id": last_seen_id,
        }).eq("id", target_id).execute()
    except Exception as exc:
        log.warning("update_monitor_last_seen failed: %s", exc)


def log_worker_action(
    company_id: str,
    action_type: str,
    platform: str,
    trigger: str,
    generated_text: str,
    status: str = "draft",
    post_id: str | None = None,
    error_msg: str | None = None,
    monitor_target_id: str | None = None,
) -> str | None:
    try:
        row = {
            "company_id":       company_id,
            "action_type":      action_type,
            "platform":         platform,
            "trigger":          trigger,
            "generated_text":   generated_text[:2000],
            "status":           status,
            "post_id":          post_id,
            "error_msg":        (error_msg or "")[:500] or None,
            "monitor_target_id": monitor_target_id,
        }
        result = _db().table("quinn_worker_log").insert(row).execute()
        return (result.data or [{}])[0].get("id")
    except Exception as exc:
        log.error("log_worker_action failed: %s", exc)
        return None


def update_heartbeat(company_id: str, error_msg: str | None = None) -> None:
    try:
        _db().table("quinn_worker_heartbeat").upsert({
            "company_id":     company_id,
            "last_seen_at":   datetime.now(timezone.utc).isoformat(),
            "worker_version": WORKER_VERSION,
            "error_msg":      (error_msg or "")[:300] or None,
        }, on_conflict="company_id").execute()
    except Exception:
        pass


# ═════════════════════════════════════════════════════════════════════════════
# QUINN AGENT BRIDGE — Call Quinn's tools directly (no HTTP round-trip)
# ═════════════════════════════════════════════════════════════════════════════

def _build_quinn(company_id: str) -> Any:
    """
    Instantiate Quinn (SocialMediaManager) for a company.
    Returns None if the company is not found or Quinn can't be built.
    """
    try:
        from app.agents.marketing.social_media_manager import SocialMediaManager
        from app.agents.registry import build_agent_context
        ctx = build_agent_context(company_id)
        return SocialMediaManager(ctx)
    except Exception as exc:
        log.error("[%s] build_quinn failed: %s", company_id[:8], exc)
        return None


def _quinn_generate_tweet(quinn: Any, topic: str, platform: str) -> str | None:
    """
    Ask Quinn to generate post copy for a given topic on a platform.
    Uses Quinn's internal LLM directly (not the full agent loop).

    Returns the generated text, or None on failure.
    """
    try:
        from app.services.content.social_channel_strategy import channel_brief
        # Quinn's _llm_json_ctx gives us structured output
        length = {
            "twitter": "200-280 chars",
            "linkedin": "600-1200 chars",
            "instagram": "400-900 chars, caption for a feed post",
            "facebook": "400-900 chars",
            "tiktok": "150-300 chars",
        }.get(platform, "400-900 chars")
        instruction = (
            f"Write ONE {platform} post about: {topic}. "
            f"Platform: {platform}. "
            f"Rules: no hashtags, {length}, "
            f"use the brand voice on file. "
            + channel_brief([platform]) + "\n"
            f"Return JSON: {{\"post_copy\": \"<the text>\"}}"
        )
        result = quinn._llm_json_ctx(instruction)
        if isinstance(result, dict) and result.get("post_copy"):
            return result["post_copy"].strip()
        # Fallback: result might be a string
        if isinstance(result, str) and len(result) > 20:
            return result.strip()
        return None
    except Exception as exc:
        log.error("_quinn_generate_tweet error: %s", exc)
        return None


def _quinn_get_trending_topic(quinn: Any) -> str | None:
    """
    Ask Quinn what to post about today based on company context and trends.
    No unrelated fallback topic when product context cannot support a choice.
    """
    try:
        instruction = (
            "What is ONE high-value topic for us to post about today on social media? "
            "Base it on our evidenced product, buyer problem and target audience. "
            "Only call something a current trend if current research is in context. "
            "Return an empty topic if there is not enough product evidence. "
            "Return JSON: {\"topic\": \"<topic in 5-15 words>\", \"angle\": \"<why this resonates>\"}"
        )
        result = quinn._llm_json_ctx(instruction)
        if isinstance(result, dict) and isinstance(result.get("topic"), str):
            return result["topic"].strip() or None
    except Exception:
        pass
    return None


def _platform_of(value: str | None) -> str:
    from app.utils.provider_utils import normalize_provider
    return normalize_provider(str(value or "").strip()) or "linkedin"


# ═════════════════════════════════════════════════════════════════════════════
# LOOP 1 — SCHEDULED POSTING
# ═════════════════════════════════════════════════════════════════════════════

# Track which (company_id, platform, slot_hour_utc, slot_minute_utc, date) have fired today
_schedule_fired: set[tuple] = set()


async def scheduled_posting_loop(company_id: str) -> None:
    """
    Every SCHEDULE_CHECK_SEC seconds, check if any post slot's hour:minute
    matches current UTC time. If yes (and not already fired today), generate
    + post (or save draft).
    """
    log.info("[%s] scheduled_posting_loop started", company_id[:8])
    while True:
        try:
            now_utc = datetime.now(timezone.utc)
            today   = now_utc.date()
            schedules = get_post_schedules(company_id)

            for slot in schedules:
                key = (company_id, slot["platform"], slot["slot_hour_utc"],
                       slot["slot_minute_utc"], str(today))
                if key in _schedule_fired:
                    continue  # Already ran this slot today

                # Fire if within 1 minute of the slot time
                slot_time = now_utc.replace(
                    hour=slot["slot_hour_utc"],
                    minute=slot.get("slot_minute_utc", 0),
                    second=0, microsecond=0,
                )
                delta_secs = abs((now_utc - slot_time).total_seconds())
                if delta_secs > SCHEDULE_CHECK_SEC:
                    continue  # Not time yet

                _schedule_fired.add(key)
                platform = _platform_of(slot.get("platform"))
                draft_mode = slot.get("draft_mode", True)

                log.info("[%s] 📅 Firing schedule slot: %s @ %02d:%02d UTC (draft=%s)",
                         company_id[:8], platform,
                         slot["slot_hour_utc"], slot.get("slot_minute_utc", 0),
                         draft_mode)

                await asyncio.get_event_loop().run_in_executor(
                    None,
                    _run_scheduled_post,
                    company_id, platform, draft_mode,
                )

        except Exception as exc:
            log.error("[%s] scheduled_posting_loop error: %s", company_id[:8], exc)

        # Prune old fire keys (yesterday's) to avoid memory growth
        if len(_schedule_fired) > 10_000:
            yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1))
            _schedule_fired.discard(
                next((k for k in _schedule_fired if k[4] == str(yesterday)), None)
            )

        await asyncio.sleep(SCHEDULE_CHECK_SEC)


def _run_scheduled_post(company_id: str, platform: str, draft_mode: bool) -> None:
    """Generate copy for this platform and queue it for approval.

    Twitter used to auto-post through tweepy while every other platform was a
    draft. That is why the worker looked Twitter-only. Live publish on any
    channel still needs the founder - Instagram also needs an image, LinkedIn
    needs an author, and an unattended loop that can post is a different
    decision than "write the copy on time".
    """
    platform = _platform_of(platform)
    quinn = _build_quinn(company_id)
    if not quinn:
        log_worker_action(company_id, "scheduled_post", platform, "schedule",
                          "", "failed", error_msg="Could not build Quinn agent")
        return

    topic = _quinn_get_trending_topic(quinn)
    if not topic:
        log_worker_action(company_id, "scheduled_post", platform, "schedule",
                          "", "failed", error_msg="No grounded product topic available")
        return
    log.info("[%s] Topic for %s post: %s", company_id[:8], platform, topic)

    post_copy = _quinn_generate_tweet(quinn, topic, platform)
    if not post_copy:
        log_worker_action(company_id, "scheduled_post", platform, "schedule",
                          f"topic={topic}", "failed",
                          error_msg="Quinn returned empty post copy")
        return

    log.info("[%s] Generated %s post (%d chars): %.80s…",
             company_id[:8], platform, len(post_copy), post_copy)

    try:
        output = quinn._execute_extra("schedule_social_post", {
            "platform": platform,
            "post_copy": post_copy,
            "scheduled_at": datetime.now(timezone.utc).isoformat(),
        })
        result = output[0] if isinstance(output, tuple) and output else output
        if not isinstance(result, dict) or result.get("success") is not True:
            reason = result.get("error") if isinstance(result, dict) else "Invalid scheduling result"
            log_worker_action(company_id, "scheduled_post", platform, "schedule",
                              post_copy, "failed", error_msg=str(reason or "Scheduling failed")[:300])
            return
        log_worker_action(company_id, "scheduled_post", platform, "schedule",
                          post_copy, "draft")
        log.info("[%s] Draft queued for founder approval (%s, draft_mode=%s)",
                 company_id[:8], platform, draft_mode)
    except Exception as exc:
        log_worker_action(company_id, "scheduled_post", platform, "schedule",
                          post_copy, "failed", error_msg=str(exc)[:300])
        log.error("[%s] Draft save failed (%s): %s", company_id[:8], platform, exc)


# ═════════════════════════════════════════════════════════════════════════════
# LOOP 2 — COMPETITOR / KEYWORD MONITOR
# ═════════════════════════════════════════════════════════════════════════════

async def monitor_loop(company_id: str) -> None:
    """Poll every monitor target on its own platform.

    This used to require Twitter keys and then `continue` on LinkedIn/IG/FB.
    WatchPass already knows how to read those; Quinn drafts a reply, never posts.
    """
    log.info("[%s] monitor_loop started", company_id[:8])
    while True:
        try:
            def _pass() -> int:
                from app.services.social.watch_pass import WatchPass

                wp = WatchPass()
                n = 0
                for target in get_monitor_targets(company_id):
                    who = target.get("handle") or target.get("keyword") or ""
                    if not who:
                        continue
                    fresh = wp._fresh(target)
                    if not fresh:
                        continue
                    newest = str(fresh[0].get("id") or fresh[0].get("post_id") or "")
                    for item in fresh:
                        _run_monitor_reply(company_id, target, item)
                        n += 1
                    wp._mark(target.get("id"), newest)
                return n

            found = await asyncio.get_event_loop().run_in_executor(None, _pass)
            if found:
                log.info("[%s] monitor_loop: %d new item(s)", company_id[:8], found)
        except Exception as exc:
            log.error("[%s] monitor_loop error: %s", company_id[:8], exc)
            update_heartbeat(company_id, error_msg=f"monitor_loop: {str(exc)[:200]}")

        await asyncio.sleep(MONITOR_POLL_SEC)


def _run_monitor_reply(company_id: str, target: dict, item: dict) -> None:
    """Draft a brand-voice reply to a monitored post. Never publishes."""
    platform = _platform_of(target.get("platform"))
    target_id = target.get("id")
    who = target.get("handle") or target.get("keyword") or "target"
    post_id = str(item.get("id") or item.get("post_id") or "")
    post_text = str(item.get("text") or item.get("content") or "").strip()

    quinn = _build_quinn(company_id)
    if not quinn:
        log_worker_action(company_id, "monitor_reply", platform, "monitor",
                          "", "failed",
                          error_msg="Could not build Quinn",
                          monitor_target_id=target_id)
        return

    if not post_text.strip():
        log_worker_action(company_id, "monitor_reply", platform, "monitor",
                          f"[replying to {who}]", "failed",
                          error_msg="No post text available to draft a specific reply",
                          monitor_target_id=target_id)
        return

    try:
        output = quinn._execute_extra("community_reply", {
            "message": post_text,
            "platform": platform,
            "context": f"Reply to {who} on {platform} post {post_id}",
        })
        result = output[0] if isinstance(output, tuple) and output else output
        reply_text = result.get("reply") if isinstance(result, dict) else None
        if (not isinstance(result, dict) or result.get("success") is not True
                or not isinstance(reply_text, str) or not reply_text.strip()):
            reason = result.get("error") if isinstance(result, dict) else "Invalid reply result"
            log_worker_action(company_id, "monitor_reply", platform, "monitor",
                              "", "failed", error_msg=str(reason or "Quinn returned empty reply")[:300],
                              monitor_target_id=target_id)
            return
        log_worker_action(company_id, "monitor_reply", platform, "monitor",
                          reply_text, "draft", monitor_target_id=target_id,
                          post_id=post_id or None)
        log.info("[%s] Monitor reply drafted for %s on %s", company_id[:8], who, platform)
    except Exception as exc:
        log_worker_action(company_id, "monitor_reply", platform, "monitor",
                          "", "failed",
                          error_msg=str(exc)[:300],
                          monitor_target_id=target_id)


# ═════════════════════════════════════════════════════════════════════════════
# LOOP 3 — ENGAGEMENT LOOP (Comments / DMs / leads)
# ═════════════════════════════════════════════════════════════════════════════

async def engagement_loop(company_id: str) -> None:
    """Comments, Instagram/Facebook DMs, and the leads they become.

    This used to call Quinn's check_mentions on Twitter only. Mentions of other
    people are WatchPass on the API heartbeat; DMs never ran here at all, so a
    worker that looked busy still never opened the inbox. CommunityPass is the
    same pass the heartbeat already runs — idempotent, so both can tick.
    """
    log.info("[%s] engagement_loop started", company_id[:8])
    while True:
        try:
            def _pass() -> dict:
                from app.services.social.community_pass import CommunityPass
                return CommunityPass().run_for_company(company_id)

            result = await asyncio.get_event_loop().run_in_executor(None, _pass)
            skipped = (result or {}).get("dm_not_connected") or []
            log.info(
                "[%s] engagement_loop: %d comments answered, %d DMs answered, "
                "%d DMs waiting, unread_on=%s",
                company_id[:8],
                len((result or {}).get("replied") or []),
                len((result or {}).get("dm_replied") or []),
                len((result or {}).get("dm_waiting") or []),
                skipped or "-",
            )
        except Exception as exc:
            log.error("[%s] engagement_loop error: %s", company_id[:8], exc)

        update_heartbeat(company_id)
        await asyncio.sleep(ENGAGEMENT_POLL_SEC)


# ═════════════════════════════════════════════════════════════════════════════
# PER-COMPANY RUNNER — All 3 loops gathered
# ═════════════════════════════════════════════════════════════════════════════

async def run_company(company_id: str, name: str) -> None:
    """Launch all 3 loops for one company concurrently."""
    log.info("[%s] Starting Quinn worker for company: %s", company_id[:8], name)
    try:
        await asyncio.gather(
            scheduled_posting_loop(company_id),
            monitor_loop(company_id),
            engagement_loop(company_id),
            return_exceptions=True,
        )
    except Exception as exc:
        log.error("[%s] run_company crashed: %s", company_id[:8], exc)


# ═════════════════════════════════════════════════════════════════════════════
# MAIN ORCHESTRATION LOOP
# ═════════════════════════════════════════════════════════════════════════════

async def main_loop() -> None:
    """
    Root loop: every GLOBAL_POLL_SEC, fetch active companies and ensure
    each one has its coroutines running. New companies are picked up
    automatically; deactivated ones are gracefully ignored (their loops
    naturally become no-ops when their schedules/targets are cleared).
    """
    log.info("══════════════════════════════════════════════════")
    log.info("  Quinn Autonomous Worker  v%s", WORKER_VERSION)
    log.info("  Global poll: every %ds", GLOBAL_POLL_SEC)
    log.info("══════════════════════════════════════════════════")

    running_companies: set[str] = set()
    tasks: dict[str, asyncio.Task] = {}

    while True:
        try:
            companies = get_active_companies()
            log.info("Active companies: %d", len(companies))

            for company in companies:
                cid  = company["id"]
                name = company.get("name", cid[:8])

                if cid not in running_companies:
                    running_companies.add(cid)
                    task = asyncio.create_task(
                        run_company(cid, name),
                        name=f"quinn-{cid[:8]}",
                    )
                    tasks[cid] = task
                    log.info("[%s] Launched worker task for '%s'", cid[:8], name)

            # Prune finished/crashed tasks so they restart next cycle
            for cid in list(tasks.keys()):
                t = tasks[cid]
                if t.done():
                    exc = t.exception() if not t.cancelled() else None
                    log.warning("[%s] Task finished (exc=%s) — will restart next cycle",
                                cid[:8], exc)
                    del tasks[cid]
                    running_companies.discard(cid)

        except Exception as exc:
            log.error("main_loop error: %s — retrying in %ds", exc, GLOBAL_POLL_SEC)

        await asyncio.sleep(GLOBAL_POLL_SEC)


def main() -> None:
    asyncio.run(main_loop())


if __name__ == "__main__":
    main()


# ══════════════════════════════════════════════════════════════════════════════
# SYSTEMD SERVICE TEMPLATE
# Save as: /etc/systemd/system/quinn-worker.service
#
# [Unit]
# Description=OrgOs Quinn Autonomous Social Worker
# After=network.target
#
# [Service]
# WorkingDirectory=/opt/orgos/backend
# ExecStart=/opt/orgos/venv/bin/python -m app.workers.quinn_worker
# Restart=on-failure
# RestartSec=15
# EnvironmentFile=/opt/orgos/backend/.env
# StandardOutput=journal
# StandardError=journal
#
# [Install]
# WantedBy=multi-user.target
#
# Then:
#   sudo systemctl daemon-reload
#   sudo systemctl enable quinn-worker
#   sudo systemctl start quinn-worker
#   sudo journalctl -u quinn-worker -f
# ══════════════════════════════════════════════════════════════════════════════
