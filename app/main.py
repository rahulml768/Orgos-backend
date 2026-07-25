import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.api.v1.router import api_router
from app.core.exceptions import AppException, app_exception_handler
from app.core.logger import get_logger

log = get_logger("orgos.heartbeat")

# Hour of day (server local time) to emit daily briefings.
BRIEFING_HOUR = 9
# How often the heartbeat wakes to check the clock.
HEARTBEAT_INTERVAL_SECONDS = 1800  # 30 min
# Pull trusted-source news every 6 hours (slots: 0-5,6-11,12-17,18-23).
NEWS_EVERY_HOURS = 6


async def _heartbeat_loop():
    """Proactive heartbeat - wakes every 30 min. Emits daily briefings at
    BRIEFING_HOUR and pulls trusted RSS news every NEWS_EVERY_HOURS. Both are
    idempotent (dedupe), so restarts don't double-run."""
    from app.core.container import container
    from app.services.news_service import NewsService
    from app.services.memory_maintenance import MemoryMaintenance
    from app.services.campaign_guardian import CampaignGuardian
    from app.services.monitoring_service import MonitoringService

    news = NewsService()
    memory = MemoryMaintenance()
    guardian = CampaignGuardian()
    monitoring = MonitoringService()
    last_news_slot = -1
    last_maint_date = None

    while True:
        try:
            now = datetime.now()
            # At or PAST the briefing hour, not only during it. `== BRIEFING_HOUR` meant
            # the whole day was skipped if the process happened to be down or restarting
            # for that one hour - a deploy at 9am silently cost the founder their morning
            # check-in, with nothing in the logs to say so. Both the briefing and the
            # proactive pass carry their own per-day dedupe, so a later tick catches up
            # exactly once instead of re-sending.
            if now.hour >= BRIEFING_HOUR:
                await asyncio.to_thread(container.briefing.generate_for_all_companies)
                # Proactive Alex - a self-initiated daily review that acts on safe signals
                # and posts a digest. Its own per-day dedupe makes the 30-min ticks within
                # the hour idempotent, so this runs once/day even though the clock matches
                # for two ticks.
                try:
                    from app.services.proactive_service import ProactiveService
                    pro_svc = ProactiveService()
                    pro = await asyncio.to_thread(pro_svc.run_for_all_companies)
                    if pro.get("posted"):
                        log.info(f"Proactive tick: {pro}")
                    # Autonomous weekly review - Friday onward (weekday 4-6), for the
                    # same catch-up reason: a Friday spent down should not cost the week's
                    # review. Sat/Sun are still the same ISO week, so the per-week marker
                    # keeps it to exactly one.
                    if now.weekday() >= 4:
                        wk = await asyncio.to_thread(pro_svc.run_weekly_for_all_companies)
                        if wk.get("posted"):
                            log.info(f"Weekly review tick: {wk}")
                except Exception as e:
                    log.warning(f"proactive heartbeat failed: {e}")

            slot = now.hour // NEWS_EVERY_HOURS
            if slot != last_news_slot:
                first_run = last_news_slot == -1
                last_news_slot = slot
                saved = await asyncio.to_thread(news.fetch_all_companies)
                if saved:
                    log.info(f"News heartbeat: {saved} new article(s) gathered")
                if slot == 0 and not first_run:
                    pruned = await asyncio.to_thread(news._news.cleanup_old, 30)
                    if pruned:
                        log.info(f"News retention: pruned {pruned} old article(s)")

            # ── Campaign Guardian: circuit breaker - every tick, auto-pause bleeders ──
            await asyncio.to_thread(guardian.guard_all_companies)

            # ── Org monitoring: workflow runtime, stale approvals, failure budgets ──
            mon = await asyncio.to_thread(monitoring.monitor_all_companies)
            if mon.get("runtime_stopped") or mon.get("stale_alerts"):
                log.info(f"Monitoring tick: {mon}")

            # ── Workflow watchdog: re-advance runs stuck mid-step (crash/network recovery) ──
            recovered = await asyncio.to_thread(container.workflow.recover_stuck_runs)
            if recovered:
                log.info(f"Workflow watchdog: recovered {recovered} stuck run(s)")

            # ── Conversation recall: summarise chats that have gone quiet ──
            # Every tick, not once a day: the summary is what makes an old thread
            # findable, and a founder who chats in the evening should be able to ask
            # about it the same night, not after tomorrow's briefing hour.
            try:
                from app.services.conversation_recall_service import ConversationRecallService
                rec = await asyncio.to_thread(
                    ConversationRecallService().summarize_idle_for_all_companies)
                if rec.get("written"):
                    log.info(f"Conversation recall tick: {rec}")
            except Exception as e:
                log.warning(f"conversation recall failed: {e}")

            # ── Memory maintenance: prune+dedupe daily, compress weekly (Sun) ──
            today = now.date()
            if last_maint_date is not None and today != last_maint_date:
                await asyncio.to_thread(memory.run_daily_all)
                if now.weekday() == 6:  # Sunday → bounded LLM compression pass
                    await asyncio.to_thread(memory.run_weekly_all)
            last_maint_date = today
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"Heartbeat tick failed: {e}")
        await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_heartbeat_loop())
    # Make the active LLM provider unmissable on boot - so a restart visibly confirms
    # which provider is live (e.g. after switching LLM_PROVIDER for speed).
    try:
        from app.core.config import LLM_PROVIDER
        log.info(f"LLM_PROVIDER active = {LLM_PROVIDER}")
    except Exception:
        pass
    log.info("Proactive heartbeat started")
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        from app.core.http_client import close_client
        close_client()


app = FastAPI(
    title="Zavorik AI API",
    version="1.0.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    lifespan=lifespan,
)

# Allowed browser origins. Configure via env on the server:
#   CORS_ORIGINS       comma-separated exact origins (MERGED with the defaults below)
#   CORS_ORIGIN_REGEX  optional regex (overrides the Vercel-preview default)
#
# The production origins are baked in, not left only to env, so the live site keeps
# working even if the server's CORS_ORIGINS is unset or misconfigured. Anything in the
# env var is merged on top (deduped), never replaced.
_DEFAULT_ORIGINS = [
    "http://localhost:3000",
    "https://zavorik.com",
    "https://www.zavorik.com",
    "https://app.zavorik.com",
]
_cors_origins = list(dict.fromkeys(
    _DEFAULT_ORIGINS
    + [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
))
# Default matches this project's Vercel deploy + preview URLs (e.g.
# orgos-frontend-vbzf.vercel.app), so a new preview build never breaks the app.
_cors_origin_regex = (
    os.getenv("CORS_ORIGIN_REGEX")
    or r"https://orgos-frontend-[a-z0-9-]+\.vercel\.app"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=_cors_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_exception_handler(AppException, app_exception_handler)


async def _global_exception_handler(request: Request, exc: Exception):
    origin = request.headers.get("origin", "")
    return JSONResponse(
        status_code=500,
        content={"success": False, "code": "INTERNAL_ERROR", "message": str(exc)},
        headers={"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Credentials": "true"},
    )

app.add_exception_handler(Exception, _global_exception_handler)

app.include_router(api_router)


@app.get("/")
def root():
    return {"name": "Zavorik AI", "version": "1.0.0", "status": "running"}


@app.get("/health")
def health():
    return {"success": True}
