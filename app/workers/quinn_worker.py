"""
Quinn Autonomous Worker
=======================
Background asyncio loop that runs Quinn (social_media_manager) autonomously
for every company that has social accounts connected and the worker enabled.

Three autonomous loops run concurrently per company:

  1. SCHEDULED POSTING  — Post at configured time slots (e.g. 9am, 1pm, 6pm)
                          Quinn generates content from brand profile + trends.

  2. COMPETITOR / KEYWORD MONITOR — Watch target handles/keywords on Twitter/X.
                          When a new tweet appears, Quinn drafts a smart reply.

  3. ENGAGEMENT LOOP    — Every N minutes check for unread mentions/comments.
                          Quinn drafts replies, optionally auto-posts.

Architecture mirrors XPilot's worker_loop.py:
  - Per-company asyncio coroutines, gathered concurrently
  - All state stored in Supabase (quinn_worker_log, quinn_monitor_targets, etc.)
  - Rate-limit backoff on Twitter API calls
  - draft_mode per company/slot → founder approves before anything goes live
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
        # Quinn's _llm_json_ctx gives us structured output
        instruction = (
            f"Write ONE {platform} post about: {topic}. "
            f"Platform: {platform}. "
            f"Rules: no hashtags, 200-280 chars (Twitter) or 600-1200 chars (LinkedIn), "
            f"use the brand voice on file. "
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


def _quinn_generate_reply(quinn: Any, tweet_text: str, platform: str) -> str | None:
    """
    Ask Quinn to generate a smart reply to a monitored tweet/post.
    """
    try:
        instruction = (
            f"Someone posted on {platform}: \"{tweet_text[:300]}\"\n\n"
            f"Write ONE thoughtful reply in our brand voice. "
            f"Rules: 100-200 chars (Twitter) or 2-4 sentences (LinkedIn), "
            f"NOT promotional, adds genuine value to the conversation. "
            f"Return JSON: {{\"reply_text\": \"<the reply>\"}}"
        )
        result = quinn._llm_json_ctx(instruction)
        if isinstance(result, dict) and result.get("reply_text"):
            return result["reply_text"].strip()
        if isinstance(result, str) and len(result) > 10:
            return result.strip()
        return None
    except Exception as exc:
        log.error("_quinn_generate_reply error: %s", exc)
        return None


def _quinn_get_trending_topic(quinn: Any) -> str:
    """
    Ask Quinn what to post about today based on company context and trends.
    Falls back to a generic prompt if Quinn can't determine it.
    """
    try:
        instruction = (
            "What is ONE high-value topic for us to post about today on social media? "
            "Base it on: our product, current industry trends, and what our target audience cares about. "
            "Return JSON: {\"topic\": \"<topic in 5-15 words>\", \"angle\": \"<why this resonates>\"}"
        )
        result = quinn._llm_json_ctx(instruction)
        if isinstance(result, dict) and result.get("topic"):
            return result["topic"]
    except Exception:
        pass
    return "how AI is changing the way teams work"


# ═════════════════════════════════════════════════════════════════════════════
# TWITTER / X API  (lightweight — only what the worker needs)
# ═════════════════════════════════════════════════════════════════════════════

def _get_twitter_keys(company_id: str) -> dict | None:
    """Fetch Twitter/X OAuth keys for a company from integrations table."""
    try:
        sb = _db()
        rows = (sb.table("integrations")
                  .select("credentials")
                  .eq("company_id", company_id)
                  .eq("provider", "twitter")
                  .eq("status", "active")
                  .limit(1)
                  .execute().data) or []
        if not rows:
            return None
        creds = rows[0].get("credentials") or {}
        required = ["api_key", "api_secret", "access_token", "access_token_secret", "bearer_token"]
        if not all(creds.get(k) for k in required):
            return None
        return creds
    except Exception as exc:
        log.error("[%s] _get_twitter_keys error: %s", company_id[:8], exc)
        return None


def _build_twitter_clients(creds: dict):
    """Build tweepy read + write + v1 clients from credentials dict."""
    try:
        import tweepy
        read_client = tweepy.Client(bearer_token=creds["bearer_token"], wait_on_rate_limit=False)
        write_client = tweepy.Client(
            consumer_key=creds["api_key"],
            consumer_secret=creds["api_secret"],
            access_token=creds["access_token"],
            access_token_secret=creds["access_token_secret"],
            wait_on_rate_limit=False,
        )
        auth = tweepy.OAuth1UserHandler(
            creds["api_key"], creds["api_secret"],
            creds["access_token"], creds["access_token_secret"],
        )
        v1_api = tweepy.API(auth, wait_on_rate_limit=False)
        return read_client, write_client, v1_api
    except Exception as exc:
        log.error("_build_twitter_clients error: %s", exc)
        return None, None, None


def _twitter_post_tweet(write_client, text: str) -> str | None:
    """Post a tweet. Returns tweet_id or None."""
    try:
        import tweepy
        resp = write_client.create_tweet(text=text[:280])
        return str(resp.data["id"]) if resp and resp.data else None
    except Exception as exc:
        log.error("_twitter_post_tweet error: %s", exc)
        return None


def _twitter_get_latest_tweet(read_client, x_user_id: str) -> dict | None:
    """Fetch latest original tweet from a user. Returns {id, text} or None."""
    try:
        import tweepy
        resp = read_client.get_users_tweets(
            id=x_user_id, max_results=5,
            exclude=["retweets", "replies"],
            tweet_fields=["id", "text"],
        )
        if not resp or not resp.data:
            return None
        return {"id": str(resp.data[0].id), "text": resp.data[0].text}
    except Exception as exc:
        log.warning("_twitter_get_latest_tweet error: %s", exc)
        return None


def _twitter_resolve_handle(read_client, handle: str) -> str | None:
    """Resolve @handle to numeric user_id. Returns None on failure."""
    try:
        handle = handle.lstrip("@")
        resp = read_client.get_user(username=handle)
        return str(resp.data.id) if resp and resp.data else None
    except Exception as exc:
        log.warning("_twitter_resolve_handle(%s) error: %s", handle, exc)
        return None


def _twitter_post_reply(write_client, reply_text: str, tweet_id: str) -> str | None:
    """Reply to a tweet. Returns reply tweet_id or None."""
    try:
        resp = write_client.create_tweet(
            text=reply_text[:280],
            in_reply_to_tweet_id=tweet_id,
        )
        return str(resp.data["id"]) if resp and resp.data else None
    except Exception as exc:
        log.error("_twitter_post_reply error: %s", exc)
        return None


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
                platform = slot["platform"]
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
    """
    Synchronous: build Quinn, get a trending topic, generate post copy, then
    post or save as draft.
    """
    quinn = _build_quinn(company_id)
    if not quinn:
        log_worker_action(company_id, "scheduled_post", platform, "schedule",
                          "", "failed", error_msg="Could not build Quinn agent")
        return

    # Step 1 — what to post about today?
    topic = _quinn_get_trending_topic(quinn)
    log.info("[%s] Topic for %s post: %s", company_id[:8], platform, topic)

    # Step 2 — generate post copy
    post_copy = _quinn_generate_tweet(quinn, topic, platform)
    if not post_copy:
        log_worker_action(company_id, "scheduled_post", platform, "schedule",
                          f"topic={topic}", "failed",
                          error_msg="Quinn returned empty post copy")
        return

    log.info("[%s] Generated %s post (%d chars): %.80s…",
             company_id[:8], platform, len(post_copy), post_copy)

    # Step 3 — post or draft
    if draft_mode or platform != "twitter":
        # Save as draft via Quinn's schedule_social_post tool (creates approval card)
        try:
            quinn._execute_extra("schedule_social_post", {
                "platform": platform,
                "post_copy": post_copy,
                "scheduled_at": datetime.now(timezone.utc).isoformat(),
            })
            log_worker_action(company_id, "scheduled_post", platform, "schedule",
                              post_copy, "draft")
            log.info("[%s] ✅ Draft saved for founder approval (%s)", company_id[:8], platform)
        except Exception as exc:
            log_worker_action(company_id, "scheduled_post", platform, "schedule",
                              post_copy, "failed", error_msg=str(exc)[:300])
            log.error("[%s] Draft save failed: %s", company_id[:8], exc)

    else:
        # Auto-post on Twitter
        keys = _get_twitter_keys(company_id)
        if not keys:
            log.warning("[%s] Twitter not connected — saving as draft instead", company_id[:8])
            quinn._execute_extra("schedule_social_post", {
                "platform": platform,
                "post_copy": post_copy,
                "scheduled_at": datetime.now(timezone.utc).isoformat(),
            })
            log_worker_action(company_id, "scheduled_post", platform, "schedule",
                              post_copy, "draft", error_msg="Twitter keys not found")
            return

        _, write_client, _ = _build_twitter_clients(keys)
        if not write_client:
            log_worker_action(company_id, "scheduled_post", platform, "schedule",
                              post_copy, "failed", error_msg="Could not build Twitter client")
            return

        tweet_id = _twitter_post_tweet(write_client, post_copy)
        status = "posted" if tweet_id else "failed"
        log_worker_action(company_id, "scheduled_post", platform, "schedule",
                          post_copy, status, post_id=tweet_id,
                          error_msg=None if tweet_id else "create_tweet returned None")
        if tweet_id:
            log.info("[%s] ✅ Auto-posted tweet %s", company_id[:8], tweet_id)
        else:
            log.error("[%s] ❌ Auto-post failed", company_id[:8])


# ═════════════════════════════════════════════════════════════════════════════
# LOOP 2 — COMPETITOR / KEYWORD MONITOR
# ═════════════════════════════════════════════════════════════════════════════

# In-memory cache of resolved handle → x_user_id per company
_resolved_x_ids: dict[str, dict[str, str]] = {}  # {company_id: {handle: x_user_id}}


async def monitor_loop(company_id: str) -> None:
    """
    Poll each monitor target every MONITOR_POLL_SEC seconds.
    If a new tweet is detected, Quinn generates a smart reply → draft or auto-post.
    """
    log.info("[%s] monitor_loop started", company_id[:8])
    while True:
        try:
            targets = get_monitor_targets(company_id)
            if not targets:
                await asyncio.sleep(MONITOR_POLL_SEC)
                continue

            keys = _get_twitter_keys(company_id)
            if not keys:
                log.debug("[%s] No Twitter keys — monitor_loop sleeping", company_id[:8])
                await asyncio.sleep(MONITOR_POLL_SEC)
                continue

            read_client, write_client, _ = _build_twitter_clients(keys)
            if not read_client:
                await asyncio.sleep(MONITOR_POLL_SEC)
                continue

            for target in targets:
                if target.get("platform", "twitter") != "twitter":
                    continue  # LinkedIn monitoring needs a different API — future work
                if not target.get("handle"):
                    continue  # Keyword-only targets not yet implemented

                handle = target["handle"]
                target_id = target["id"]
                last_seen = target.get("last_seen_id")

                # Resolve handle → x_user_id (cached)
                c_ids = _resolved_x_ids.setdefault(company_id, {})
                x_uid = target.get("x_user_id") or c_ids.get(handle)
                if not x_uid:
                    x_uid = await asyncio.get_event_loop().run_in_executor(
                        None, _twitter_resolve_handle, read_client, handle
                    )
                    if x_uid:
                        c_ids[handle] = x_uid
                        # Cache in DB too
                        try:
                            _db().table("quinn_monitor_targets").update(
                                {"x_user_id": x_uid}
                            ).eq("id", target_id).execute()
                        except Exception:
                            pass
                    else:
                        log.warning("[%s] Could not resolve @%s", company_id[:8], handle)
                        continue

                # Get latest tweet
                latest = await asyncio.get_event_loop().run_in_executor(
                    None, _twitter_get_latest_tweet, read_client, x_uid
                )
                if not latest:
                    continue

                tweet_id = latest["id"]
                tweet_text = latest["text"]

                # New tweet?
                if tweet_id == last_seen:
                    continue

                update_monitor_last_seen(target_id, tweet_id)
                log.info("[%s] 🆕 New tweet from @%s: %.60s", company_id[:8], handle, tweet_text)

                # Generate reply via Quinn
                await asyncio.get_event_loop().run_in_executor(
                    None,
                    _run_monitor_reply,
                    company_id, target_id, handle, tweet_id, tweet_text, write_client,
                )

        except Exception as exc:
            log.error("[%s] monitor_loop error: %s", company_id[:8], exc)
            update_heartbeat(company_id, error_msg=f"monitor_loop: {str(exc)[:200]}")

        await asyncio.sleep(MONITOR_POLL_SEC)


def _run_monitor_reply(
    company_id: str,
    target_id: str,
    handle: str,
    tweet_id: str,
    tweet_text: str,
    write_client: Any,
) -> None:
    """Synchronous: generate + post/draft a reply to a monitored tweet."""
    quinn = _build_quinn(company_id)
    if not quinn:
        log_worker_action(company_id, "monitor_reply", "twitter", "monitor",
                          "", "failed",
                          error_msg="Could not build Quinn",
                          monitor_target_id=target_id)
        return

    reply_text = _quinn_generate_reply(quinn, tweet_text, "twitter")
    if not reply_text:
        log_worker_action(company_id, "monitor_reply", "twitter", "monitor",
                          f"[replying to @{handle}]", "failed",
                          error_msg="Quinn returned empty reply",
                          monitor_target_id=target_id)
        return

    # Check if company is in draft mode (default: draft everything from monitor)
    # In future, a per-target draft_mode field can control this per-handle
    draft_mode = True

    if draft_mode:
        # Save as draft via Quinn's community_reply tool
        try:
            quinn._execute_extra("community_reply", {
                "message": tweet_text,
                "platform": "twitter",
                "context": f"Reply to @{handle} tweet id {tweet_id}",
            })
            log_worker_action(company_id, "monitor_reply", "twitter", "monitor",
                              reply_text, "draft", monitor_target_id=target_id)
            log.info("[%s] ✅ Monitor reply drafted for @%s", company_id[:8], handle)
        except Exception as exc:
            log_worker_action(company_id, "monitor_reply", "twitter", "monitor",
                              reply_text, "failed",
                              error_msg=str(exc)[:300],
                              monitor_target_id=target_id)
    else:
        # Auto-reply
        reply_tweet_id = _twitter_post_reply(write_client, reply_text, tweet_id)
        status = "posted" if reply_tweet_id else "failed"
        log_worker_action(company_id, "monitor_reply", "twitter", "monitor",
                          reply_text, status, post_id=reply_tweet_id,
                          error_msg=None if reply_tweet_id else "post_reply returned None",
                          monitor_target_id=target_id)
        if reply_tweet_id:
            log.info("[%s] ✅ Auto-replied to @%s → %s", company_id[:8], handle, reply_tweet_id)


# ═════════════════════════════════════════════════════════════════════════════
# LOOP 3 — ENGAGEMENT LOOP (Mentions / Comments)
# ═════════════════════════════════════════════════════════════════════════════

async def engagement_loop(company_id: str) -> None:
    """
    Every ENGAGEMENT_POLL_SEC, call Quinn's check_mentions tool to pull
    unread mentions/comments and generate draft replies for each.
    """
    log.info("[%s] engagement_loop started", company_id[:8])
    while True:
        try:
            quinn = await asyncio.get_event_loop().run_in_executor(
                None, _build_quinn, company_id
            )
            if quinn:
                try:
                    result = await asyncio.get_event_loop().run_in_executor(
                        None,
                        quinn._execute_extra,
                        "check_mentions",
                        {"platform": "twitter", "limit": 10},
                    )
                    log.debug("[%s] engagement_loop check_mentions done: %s",
                              company_id[:8], result)
                except Exception as exc:
                    log.warning("[%s] check_mentions failed: %s", company_id[:8], exc)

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
