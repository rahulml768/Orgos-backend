import asyncio
import os
from functools import lru_cache
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.api.v1.router import api_router
from app.core.exceptions import AppException, app_exception_handler
from app.core.logger import get_logger
from app.core import memory_probe

log = get_logger("orgos.heartbeat")

# Hour of day in each company's local timezone to emit daily briefings.
BRIEFING_HOUR = 9
# How often the heartbeat wakes to check the clock.
HEARTBEAT_INTERVAL_SECONDS = 1800  # 30 min
# Pull trusted-source news every 6 hours (slots: 0-5,6-11,12-17,18-23).
NEWS_EVERY_HOURS = 6


def _service(label: str, module: str, cls: str):
    """Build one heartbeat job, or return None and say which one is off.

    These used to be five plain imports at the top of the loop. Any one of them failing
    - a dependency not installed on a new machine is enough - raised before the loop
    started, so the task died and NOTHING ticked: no briefing, no guardian, no
    monitoring, no hiring. An RSS parser could cost the daily briefing.

    A feature that cannot be built is a feature that is off, not a reason for the other
    six to be off too. It is logged at error level because the symptom is that nothing
    happens, and nothing happening is the hardest failure to notice.
    """
    try:
        import importlib
        return getattr(importlib.import_module(module), cls)()
    except Exception as e:
        log.error(f"Heartbeat: {label} is DISABLED - {e}")
        return None


# How long any one job may hold the tick. Generous - these are batch passes over every
# company, not request handlers - but finite, which is the entire point.
STEP_TIMEOUT_SECONDS = 300
# Jobs that run LLM agents get longer: a proactive review is nine tool rounds per company,
# and killing a real one mid-think would be worse than the wait.
AGENT_STEP_TIMEOUT_SECONDS = 900

# The worker, not the cancelled asyncio waiter, owns this reservation. A timeout
# cannot stop a Python thread; the next tick must not duplicate its side effects.
_running_steps: set[tuple[int, str]] = set()
_running_steps_lock = threading.Lock()


async def _step(label: str, service, method: str, *args, timeout: float | None = None):
    """Run one heartbeat job. Neither its failure NOR its hanging may cost the jobs after it.

    The tick body was a single try, so the first job to raise silently skipped every
    job below it - and would keep skipping them on every tick that failed the same way.

    Catching the exception fixed crashes and did nothing for the worse failure. A job that
    HANGS - an HTTP call with no timeout, an LLM that never returns - leaves this await
    pending forever: the tick never finishes, every job below it never runs again, and the
    loop never reaches its sleep, so the heartbeat is dead. Silently, permanently, with
    nothing in the logs after the last line it managed to print. The jobs most likely to
    hang are the ones that run agents, which is to say the most important ones.

    A caveat worth knowing: this frees the LOOP, not the thread. Python cannot kill a
    running thread, so a hung job keeps its executor slot until it returns on its own. That
    is a leak, and it is still enormously better than a dead heartbeat - the next tick runs.
    """
    if service is None:
        return None
    if timeout is None:
        timeout = STEP_TIMEOUT_SECONDS

    def run_once():
        key = (id(service), method)
        with _running_steps_lock:
            if key in _running_steps:
                log.warning(f"Heartbeat: {label} is still running - skipping duplicate")
                return None
            _running_steps.add(key)
        try:
            return getattr(service, method)(*args)
        finally:
            with _running_steps_lock:
                _running_steps.discard(key)

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(run_once), timeout=timeout)
    except asyncio.CancelledError:                 # shutdown, not a job failure
        raise
    except (asyncio.TimeoutError, TimeoutError):
        # Loud, because a job that hangs every tick is a real fault that would otherwise
        # look exactly like a job that has nothing to do.
        log.error(f"Heartbeat: {label} TIMED OUT after {timeout:.0f}s - skipping it this "
                  f"tick (its thread may still be running)")
        return None
    except Exception as e:
        log.warning(f"Heartbeat: {label} failed - {e}")
        return None


async def _step_per_company(label: str, service, *, budget: float = AGENT_STEP_TIMEOUT_SECONDS):
    """A heavy job run per company - a few at a time, fairly - instead of one long walk.

    Same contract as _step: never raises, never holds the tick past its budget. See
    core/company_fanout for why the walk over every company had to become this.
    """
    if service is None:
        return None
    from app.core.company_fanout import fresh, run_per_company
    from app.repositories.company_repository import CompanyRepository

    make = fresh(service)

    def run():
        companies = CompanyRepository().get_all() or []
        return run_per_company(
            label, companies,
            lambda company: make().run_for_company(company["id"], company=company),
            budget_seconds=budget)

    try:
        return await asyncio.wait_for(asyncio.to_thread(run), timeout=budget + 120)
    except asyncio.CancelledError:
        raise
    except (asyncio.TimeoutError, TimeoutError):
        log.error(f"Heartbeat: {label} TIMED OUT listing or dispatching companies")
        return None
    except Exception as e:
        log.warning(f"Heartbeat: {label} failed - {e}")
        return None


async def _heartbeat_loop():
    """Proactive heartbeat - wakes every 30 min. Emits daily briefings at
    BRIEFING_HOUR and pulls trusted RSS news every NEWS_EVERY_HOURS. Both are
    idempotent (dedupe), so restarts don't double-run."""
    from app.core.container import container

    # Built once, and independently - see _service. What is off is said here, at boot,
    # rather than as the same warning every thirty minutes forever.
    news = _service("news", "app.services.social.news_service", "NewsService")
    memory = _service("memory maintenance", "app.services.memory.memory_maintenance",
                      "MemoryMaintenance")
    mcp_oauth = _service("mcp oauth purge", "app.mcp.oauth_store", "OAuthMaintenance")
    kb_embeddings = _service("knowledge base embeddings", "app.services.knowledge_base.ingest",
                             "PendingEmbeddings")
    guardian = _service("campaign guardian", "app.services.campaign_guardian",
                        "CampaignGuardian")
    ppc_auto = _service("ppc automation", "app.services.analytics.google_ads_automation",
                        "GoogleAdsAutomation")
    community = _service("community pass", "app.services.social.community_pass",
                         "CommunityPass")
    due_posts = _service("due posts", "app.services.social.due_posts", "DuePosts")
    sales_events = _service("sales events", "app.services.outreach.sales_event_worker", "SalesEventWorker")
    sales_automation = _service("sales automation", "app.services.outreach.sales_automation_service",
                                "SalesAutomationService")
    watch = _service("watch pass", "app.services.social.watch_pass", "WatchPass")
    monitoring = _service("org monitoring", "app.services.company.monitoring_service",
                          "MonitoringService")
    proactive = _service("proactive review", "app.services.company.proactive_service",
                         "ProactiveService")
    recall = _service("conversation recall", "app.services.memory.conversation_recall_service",
                      "ConversationRecallService")
    hiring = _service("hiring", "app.services.hiring.hiring_tick_service", "HiringTick")
    marketing = _service("marketing", "app.services.marketing_tick_service", "MarketingTick")
    inbound_triage = _service("inbound triage",
                              "app.services.inbox.inbound_triage_service",
                              "InboundTriageService")
    inbound_extract = _service("inbound extract",
                               "app.services.inbox.inbound_extract_service",
                               "InboundExtractService")
    reply_identity = _service("reply identity",
                              "app.services.inbox.reply_identity_service",
                              "ReplyIdentityService")
    inbound_reply = _service("inbound reply",
                             "app.services.inbox.inbound_reply_service",
                             "InboundReplyService")
    scheduling_replies = _service("scheduling replies",
                                  "app.services.scheduling.scheduling_reply_service",
                                  "SchedulingReplyService")
    declines = _service("declined invites", "app.services.scheduling.declined_invite_service",
                        "DeclinedInviteService")
    travel = _service("travel bookings", "app.services.travel_ingest_service",
                      "TravelIngest")
    reminders = _service("meeting reminders", "app.services.scheduling.meeting_reminder_service",
                         "MeetingReminderService")
    gmail_inbox = _service("gmail inbox", "app.services.inbox.gmail_inbox_sync",
                           "GmailInboxSync")
    bounce_watch = _service("bounce watch", "app.services.outreach.bounce_watch", "BounceWatch")
    ai_visibility = _service("ai visibility", "app.services.ai_visibility.tracker", "VisibilityTracker")
    inbox_filter = _service("inbox filter", "app.services.inbox.inbox_filter_service",
                            "InboxFilter")
    inbox_judge = _service("inbox judge", "app.services.inbox.inbox_judge_service",
                           "InboxJudge")
    mail_classifier = _service("mail classifier", "app.services.inbox.mail_work_gate",
                               "MailClassifier")
    sent_promises = _service("sent promises", "app.services.inbox.sent_commitment_service",
                             "SentCommitmentReader")
    proactive_work = _service("proactive work", "app.services.company.proactive_work_service",
                               "ProactiveWorkService")
    initiative_runner = _service("initiative steps", "app.services.company.initiative_runner",
                                 "InitiativeRunner")
    departments = _service("department loop", "app.services.departments.loop",
                           "DepartmentLoop")
    marketing_setup = _service("marketing setup", "app.services.departments.marketing_setup", "MarketingSetup")
    lead_replies = _service("lead replies", "app.services.departments.lead_replies",
                            "LeadReplies")
    promise_reminders = _service("promise reminders",
                                 "app.services.inbox.promise_reminder_service",
                                 "PromiseReminder")
    inbox_memory = _service("inbox memory", "app.services.inbox.inbox_memory_ingest",
                            "InboxMemoryIngest")
    calendar_memory = _service("calendar memory", "app.services.scheduling.calendar_memory_ingest",
                               "CalendarMemoryIngest")
    approval_sla = _service("approval SLA", "app.services.workflow.approval_sla_service", "ApprovalSLA")
    meetings = _service("meeting prep", "app.services.scheduling.meeting_prep_service",
                        "MeetingPrepService")
    replies = _service("candidate replies", "app.services.hiring.candidate_reply_service",
                       "CandidateReplyService")
    competitors = _service("competitor intake", "app.services.content.competitor_intake",
                           "CompetitorIntake")
    team_roster = _service("weekly team roster", "app.services.team_report_service",
                           "TeamReportService")
    last_news_slot = -1
    last_maint_date = None

    while True:
        tick_started = time.monotonic()
        try:
            now = datetime.now()
            # The briefing hour is no longer checked here at all - it is checked per
            # company, inside each sweep, against that company's own clock. The server
            # runs on UTC, so one global gate meant a founder in Asia/Kolkata received
            # their MORNING check-in at half past one in the afternoon; the job was never
            # broken, it just arrived at the wrong end of their day.
            #
            # So this ticks every half hour and passes the hour down. Two things keep that
            # from sending anything twice: each sweep skips a company whose local morning
            # has not arrived, and each job keeps its own per-day marker - which is also
            # why a deploy during the briefing hour no longer costs that day's briefing.
            if True:
                # ONE EMAIL A MORNING. Alex's update and the weekly review go first and reach the
                # chat, the app and Slack on their own; the morning briefing goes last and its
                # email carries them both. Sent in the other order, a founder had two emails
                # every morning, three minutes apart, and three on the review's day.
                #
                # Proactive Alex - a self-initiated daily review that acts on safe signals
                # and posts a digest. Its own per-day dedupe makes the 30-min ticks within
                # the hour idempotent, so this runs once/day even though the clock matches
                # for two ticks.
                pro = await _step("proactive review", proactive,
                                  "run_for_all_companies", BRIEFING_HOUR,
                                  timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
                if pro.get("posted"):
                    log.info(f"Proactive tick: {pro}")
                # Autonomous weekly review - Friday onward (weekday 4-6), for the same
                # catch-up reason: a Friday spent down should not cost the week's review.
                # Sat/Sun are still the same ISO week, so the per-week marker keeps it to
                # exactly one.
                wk = await _step("weekly review", proactive,
                                 "run_weekly_for_all_companies", BRIEFING_HOUR,
                                 timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
                if wk.get("posted"):
                    log.info(f"Weekly review tick: {wk}")
                await _step("daily briefing", container.briefing,
                            "generate_for_all_companies", BRIEFING_HOUR)

                # The team roster, once a week, with the week's new arrivals highlighted.
                # No weekday gate: the per-week marker inside makes it weekly, so a server
                # that was down on Monday still sends it - and the week it would have been
                # skipped is exactly the week somebody joined.
                roster = await _step("weekly team roster", team_roster,
                                     "run_weekly_all") or {}
                if roster.get("sent"):
                    log.info(f"Team roster tick: {roster}")

            slot = now.hour // NEWS_EVERY_HOURS
            if slot != last_news_slot:
                first_run = last_news_slot == -1
                last_news_slot = slot
                saved = await _step("news", news, "fetch_all_companies")
                if saved:
                    log.info(f"News heartbeat: {saved} new article(s) gathered")
                if slot == 0 and not first_run:
                    pruned = await _step("news retention", getattr(news, "_news", None),
                                         "cleanup_old", 30)
                    if pruned:
                        log.info(f"News retention: pruned {pruned} old article(s)")

            # ── Community: comments, DMs and the leads they turn into - every tick ──
            # Not on the briefing hour. Someone asking what something costs is a lead
            # with a shelf life of hours, and answering them tomorrow morning is the
            # same as not answering. Idempotent by construction: the sweep skips every
            # comment it has already handled, so a quiet tick reads and stops.
            comm = await _step("community pass", community, "run_for_all_companies") or {}
            await _step("sales events", sales_events, "run_once")
            # Document pieces saved while the embedding provider was rate-limited are
            # searchable by words already; this gives them their vectors.
            await _step("knowledge base embeddings", kb_embeddings, "run_once")
            # The connector's OAuth endpoints take requests without sign-in; this keeps
            # what they leave behind to what can still be used.
            await _step("mcp oauth purge", mcp_oauth, "run_once")
            await _step("marketing setup", marketing_setup, "run_for_all_companies")
            await _step("sales automation", sales_automation, "run_once")

            # Posts the founder approved FOR a time, now that the time has come. Its own
            # step so a slow platform cannot hold up the rest of the tick, and so a
            # failure here is reported as itself rather than as "community pass failed".
            due = await _step("due posts", due_posts, "run_for_all_companies") or {}

            # THE ONE THING THAT KEEPS RUNNING. A watcher belongs in a loop that is
            # already up, not in a second process: app/workers/quinn_worker.py is this
            # loop written for systemd, and its heartbeat table has never had a row -
            # a separate process does not solve "nobody starts it", it is the thing
            # nobody starts. Its own step so a slow platform read cannot hold the tick.
            watched = await _step("watch pass", watch, "run_for_all_companies") or {}
            if watched.get("new"):
                log.info(f"[tick] watch: {watched.get('new')} new item(s) across "
                         f"{watched.get('targets')} target(s)")
            if due.get("published") or due.get("failed"):
                log.info(f"[tick] due posts: {due.get('published')} published, "
                         f"{due.get('failed')} failed")
            if comm.get("leads") or comm.get("asked") or comm.get("dm_skipped"):
                log.info(f"Community tick: {comm}")

            # ── Campaign Guardian: circuit breaker - every tick, auto-pause bleeders ──
            await _step("campaign guardian", guardian, "guard_all_companies")

            # ── Google Ads PPC automation: Tier-1 protective mutates + Tier-2 approvals ──
            # Once per company local day (same briefing-hour gate as proactive). Never
            # enables/launches campaigns or does major budget increases.
            ppc = await _step("ppc automation", ppc_auto, "run_for_all_companies",
                              BRIEFING_HOUR, timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if ppc.get("tier1") or ppc.get("tier2") or ppc.get("alerts"):
                log.info(f"PPC automation tick: {ppc}")

            # ── Org monitoring: workflow runtime, stale approvals, failure budgets ──
            mon = await _step("org monitoring", monitoring, "monitor_all_companies") or {}
            if mon.get("runtime_stopped") or mon.get("stale_alerts"):
                log.info(f"Monitoring tick: {mon}")

            # ── Workflow watchdog: re-advance runs stuck mid-step (crash/network recovery) ──
            recovered = await _step("workflow watchdog", container.workflow,
                                    "recover_stuck_runs")
            if recovered:
                log.info(f"Workflow watchdog: recovered {recovered} stuck run(s)")

            # ── Hiring: screen who is waiting on us - every tick, not once a day ──
            # Somebody applied through the careers page and is now waiting on a company
            # that does not know they exist. Thirty minutes is a reasonable wait; a day
            # is not, and until this ran the wait was however long it took a person to
            # remember. It stops at the stages that need a human - see the service.
            hire = await _step("hiring", hiring, "run_for_all_companies",
                               timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if hire.get("screened") or hire.get("tested"):
                log.info(f"Hiring tick: {hire}")
            if hire.get("waiting_on_a_person"):
                # Said out loud rather than left in a counter nobody reads. These are people
                # who were assessed within half an hour and have been waiting on a human
                # ever since - the queue this whole thing exists to stop being silent.
                log.info(f"Hiring: {hire['waiting_on_a_person']} candidate(s) waiting on a person")

            # ── Marketing: put written content in front of an audience - every tick ──
            # The autonomous pass writes content and is architecturally barred from
            # publishing it, so drafts accumulated with `platform` and `scheduled_at` NULL
            # and no route to anybody. This places them on connected channels, fans one
            # piece out across those channels, and publishes what is waiting on nothing we
            # do not already have. Auto-publish is per-company opt-in; without it this
            # still places and still raises ONE approval per piece instead of three.
            mkt = await _step_per_company("marketing", marketing) or {}
            if mkt.get("published") or mkt.get("placed") or mkt.get("gated"):
                log.info(f"Marketing tick: {mkt}")

            # ── Mailbox: read what arrived, act on none of it ─────────────────
            # Off for every workspace that has not said yes - Composio's Gmail scope covers
            # the whole mailbox and was granted in order to SEND, which is not the same as
            # having been asked. Where it is on, this only writes rows: the sweeps below
            # take `source = 'forward'` and leave these alone until there are real numbers
            # to build a filter from. See scripts/inbox_report.py.
            inbox = await _step("gmail inbox", gmail_inbox, "run_for_all_companies") or {}
            if inbox.get("stored") or inbox.get("failed"):
                log.info(f"Gmail inbox sync: {inbox}")

            # Right after the mailbox is read: a Sales email that bounced marks its address
            # dead before any later job (a follow-up, the inbox triage) can act on either.
            bounced = await _step("bounce watch", bounce_watch, "sweep") or {}
            # Weekly per company, claimed in the database, so every process may run it safely.
            seen = await _step("ai visibility", ai_visibility, "run_due",
                               timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if seen.get("claimed"):
                log.info(f"AI visibility: {seen}")
            if bounced.get("bounced"):
                log.info(f"Bounce watch: {bounced}")

            # Free tiers first, so the model only ever sees what evidence could not settle.
            # Measured on a real business mailbox: 317 of 426 settled here for nothing.
            sorted_ = await _step("inbox filter", inbox_filter, "sweep") or {}
            if any(sorted_.values()):
                log.info(f"Inbox filter: {sorted_}")

            # And the model on the remainder - six a week on that same mailbox. It may
            # surface or hold, never drop, and everything held stays readable.
            judged = await _step("inbox judge", inbox_judge, "sweep",
                                 timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if any(judged.values()):
                log.info(f"Inbox judge: {judged}")

            # What each surfaced message IS - a person, a platform notice, a job alert -
            # decided once, before anything that replies, asks or lists acts on it.
            classified = await _step("mail classifier", mail_classifier, "sweep",
                                     timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if classified.get("classified"):
                log.info(f"Mail classifier: {classified}")

            # ── Scheduling: answers to the question WE asked ────────────────
            # Before generic inbox triage/reply, because an offered-time response already
            # has an owning workflow. Letting the generic drafter run first creates a
            # second reply approval beside the scheduling response; on a hard decline it
            # can later send after the thread was explicitly closed. The scheduler marks
            # every consumed message out of the generic lane.
            sched = await _step("scheduling replies", scheduling_replies, "sweep") or {}
            if any(v for k, v in sched.items() if k != "unread"):
                log.info(f"Scheduling reply sweep: {sched}")

            # A lead answering Sales - after the scheduler (an answer to offered times is
            # its), before the generic lane, which would hold a two-line "send pricing?"
            # from an unknown address and never answer it. Sales marks what it takes.
            leads = await _step("lead replies", lead_replies, "run_for_all_companies",
                                timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if any(v for k, v in leads.items() if k != "linked"):
                log.info(f"Lead replies: {leads}")

            # ── What the mail leaves behind ───────────────────────────────────
            # Everything above handles one message and forgets it, so the fifteenth email
            # from a client arrived with no more context than the first. This keeps a card
            # per person - filed by ADDRESS, because a name has never identified anybody -
            # so "what's the story with Rachel" has an answer. Placed after the judge on
            # purpose: `attention` is what marks a message as correspondence, and this
            # reads that verdict rather than guessing again.
            mem = await _step("inbox memory", inbox_memory, "sweep",
                              timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if mem.get("read"):
                log.info(f"Inbox memory: {mem}")

            # What the founder PROMISED in sent mail, where they agreed to it being read
            # (migration 121). Before proactive work, so a promise found this tick can be
            # queued for preparation in the same tick.
            promised = await _step("sent promises", sent_promises, "sweep",
                                   timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if any(promised.values()):
                log.info(f"Sent promises: {promised}")

            # New evidence can become prepared work during the day, independently
            # of the daily review's already-ran marker. The queue owns dedupe.
            work = await _step_per_company("proactive work", proactive_work) or {}
            if any(work.values()):
                log.info(f"Proactive work: {work}")

            # Departments that notice things in their own area. The watchers are queries;
            # a director is woken only when one finds something not already decided about,
            # and its work runs here, within the department's caps.
            noticed = await _step_per_company("department loop", departments) or {}
            if any(noticed.values()):
                log.info(f"Department loop: {noticed}")

            # A plan's steps, each handed to its team on the day the plan gave it. One
            # step per company per tick: it is a department's worth of work, and the plan
            # is the schedule - nothing here decides a date of its own.
            moved = await _step_per_company("initiative steps", initiative_runner) or {}
            if any(moved.values()):
                log.info(f"Initiative steps: {moved}")

            # After preparation, so a reminder can say "the draft is ready" about work
            # finished in this same tick. No model call: it reads states and says them.
            nudged = await _step("promise reminders", promise_reminders, "sweep") or {}
            if nudged.get("reminded"):
                log.info(f"Promise reminders: {nudged}")

            # Meetings, on the same principle and a fraction of the cost - no model call in
            # this path at all, because who was in a room and for how long is something the
            # calendar states rather than something to be judged.
            cal = await _step("calendar memory", calendar_memory, "sweep") or {}
            if cal.get("meetings"):
                log.info(f"Calendar memory: {cal}")

            # ── Forwarded email: the backstop, not the main path ──────────────
            # Triage normally runs the moment the email lands, from the webhook. This
            # catches what that missed - a restart mid-task, a model blip, mail that
            # arrived while a key was wrong. Without it those rows sit untriaged forever
            # and look identical to mail nobody sent.
            tri = await _step("inbound triage", inbound_triage, "sweep") or {}
            if tri.get("triaged") or tri.get("failed"):
                log.info(f"Inbound triage sweep: {tri}")

            ext = await _step("inbound extract", inbound_extract, "sweep") or {}
            if ext.get("extracted") or ext.get("failed"):
                log.info(f"Inbound extract sweep: {ext}")

            ident = await _step("reply identity", reply_identity, "sweep") or {}
            if ident.get("resolved") or ident.get("asked"):
                log.info(f"Reply identity sweep: {ident}")

            # The reply itself - written here, sent by nobody. What this pass produces is
            # an approval waiting on the founder. It also catches the emails that were held
            # back for the address question: once they answer it, the identity sweep above
            # resolves the row and this drafts it on the same tick.
            drafted = await _step("inbound reply", inbound_reply, "sweep",
                                  timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if drafted.get("drafted") or drafted.get("failed"):
                log.info(f"Inbound reply sweep: {drafted}")

            # ── Chase-ups: NOT SCHEDULED ──────────────────────────────────────
            # It drafted one fixed sentence - "your message hasn't been forgotten, I'm
            # coming back to you shortly" - for everyone on the waiting list. The founder
            # saw a queue of them, the same words to every thread, addressed to project-tool
            # relay addresses (a platform message is answered on the platform, never by
            # email to its relay). A sentence that answers nothing is exactly what the
            # inbound drafter already refuses to raise; the waiting list still shows who is
            # waiting, and a real reply is Alex's to draft. A card already raised still
            # sends if approved - that goes through ApprovalService, not this sweep.

            # ── Declined invitations: the clearest signal the calendar has ────
            # Same ending as "I'm out Thursday" - a slot that is not happening and a
            # person who still needs a time - so it reuses that loop, triggered by a
            # fact Google states rather than anything anybody had to notice.
            dec = await _step("declined invites", declines, "run_for_all_companies") or {}
            if dec.get("reoffered") or dec.get("handed_back"):
                log.info(f"Declined invites: {dec}")

            # ── Bookings out of the mailbox and into the diary ────────────────
            # Nothing leaves here - it writes rows. The point is that everything which
            # reads the diary, including what scheduling offers to strangers, stops
            # being wrong about the days somebody is on a plane.
            trv = await _step("travel bookings", travel, "run_for_all_companies") or {}
            if trv.get("booked") or trv.get("rejected"):
                log.info(f"Travel bookings: {trv}")

            # ── Reminding the other person, the day before ────────────────────
            # The founder already gets a brief two hours out. Nobody reminds the guest,
            # who agreed to a time days ago and has not thought about it since.
            rem = await _step("meeting reminders", reminders, "run_for_all_companies") or {}
            if rem.get("reminded"):
                log.info(f"Meeting reminders: {rem}")

            # ── Approval SLA: chase what is live, retire what is not - every tick ──
            # An approval was announced once, at creation, and then never mentioned again:
            # five publish approvals sat pending for a month while the content they gated
            # went stale. Escalation re-asks with the copy attached; expiry clears the dead
            # rows that were making the live ones impossible to find.
            sla = await _step("approval SLA", approval_sla, "run_for_all_companies") or {}
            if sla.get("escalated") or sla.get("expired"):
                log.info(f"Approval SLA tick: {sla}")

            # ── Meetings: brief before, follow up after - every tick, never once a day ──
            # This is the one pass whose value is entirely in its timing. A brief on a 4pm
            # call is worth reading at 2pm and worth nothing at 9am, and by tomorrow's
            # briefing hour the meeting has already happened. Each meeting carries its own
            # marker, so the overlapping 30-min ticks send exactly one of each.
            meet = await _step("meeting prep", meetings, "run_for_all_companies",
                               timeout=AGENT_STEP_TIMEOUT_SECONDS) or {}
            if meet.get("briefed") or meet.get("followed_up"):
                log.info(f"Meeting tick: {meet}")

            # ── Candidate replies: read the mailbox they actually write back to ──
            # Everything a candidate is sent leaves from the platform's mailbox, so their
            # answers arrive here and nowhere else. Until this ran they arrived nowhere.
            got = await _step("candidate replies", replies, "run_once") or {}
            if got.get("filed") or got.get("unmatched"):
                log.info(f"Candidate replies: {got}")

            # ── Competitors: ask who they are; never decide it for them ──
            # A workspace with no rivals on file has a brand profile positioned against
            # nobody - the strategist will not invent them, and neither will this. It only
            # puts the question in front of founders who were never asked (signup asks the
            # rest), which is two reads per company and no model call. Once a company has
            # been asked, the unique index means it is never asked again.
            comp = await _step("competitor intake", competitors,
                               "run_for_all_companies") or {}
            if comp.get("asked"):
                log.info(f"Competitor intake tick: {comp}")

            # ── Conversation recall: summarise chats that have gone quiet ──
            # Every tick, not once a day: the summary is what makes an old thread
            # findable, and a founder who chats in the evening should be able to ask
            # about it the same night, not after tomorrow's briefing hour.
            rec = await _step("conversation recall", recall,
                              "summarize_idle_for_all_companies") or {}
            if rec.get("written"):
                log.info(f"Conversation recall tick: {rec}")

            # ── Memory maintenance: prune+dedupe daily, compress weekly (Sun) ──
            today = now.date()
            if last_maint_date is not None and today != last_maint_date:
                await _step("memory maintenance", memory, "run_daily_all")
                if now.weekday() == 6:  # Sunday → bounded LLM compression pass
                    await _step("weekly memory compression", memory, "run_weekly_all")
            last_maint_date = today
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"Heartbeat tick failed: {e}")
        # One line per pass saying what this process actually weighs. A host that kills
        # the service for exceeding its memory says only that it happened; this says what
        # it was doing and what was holding the memory - see core/memory_probe.py.
        memory_probe.tick("after heartbeat tick")
        # Start to start, not end to start: a tick that took twenty minutes used to be
        # followed by thirty more of sleep, so "every 30 minutes" quietly became every 50,
        # and got slower with every company added. A floor keeps an overrunning tick from
        # spinning.
        elapsed = time.monotonic() - tick_started
        if elapsed > HEARTBEAT_INTERVAL_SECONDS:
            log.warning(f"Heartbeat: tick took {elapsed / 60:.0f} min - longer than the "
                        f"{HEARTBEAT_INTERVAL_SECONDS // 60}-min interval")
        await asyncio.sleep(max(60.0, HEARTBEAT_INTERVAL_SECONDS - elapsed))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_heartbeat_loop())
    from app.services.scheduling.assistant_schedules import schedule_loop
    reminder_task = asyncio.create_task(schedule_loop("reminder"))
    watch_task = asyncio.create_task(schedule_loop("watch"))
    from app.services.routines.worker import start_workers
    routines_stop, routine_tasks = start_workers()      # ROUTINE_WORKERS per process; leases keep them apart
    # Make the active LLM provider unmissable on boot - so a restart visibly confirms
    # which provider is live (e.g. after switching LLM_PROVIDER for speed).
    try:
        from app.core.config import LLM_PROVIDER
        log.info(f"LLM_PROVIDER active = {LLM_PROVIDER}")
    except Exception:
        pass
    memory_probe.start()
    # A playbook being written when the last process stopped is started again now, not after
    # its 45-minute lease and the next 30-minute heartbeat.
    try:
        from app.services.departments.marketing_setup import MarketingSetup
        await asyncio.to_thread(MarketingSetup().resume_orphaned)
    except Exception as exc:
        log.warning(f"Interrupted marketing setups not resumed: {type(exc).__name__}")
    log.info("Proactive heartbeat started")
    # The MCP connector's session manager. A mounted app's own lifespan never runs, so
    # without this every /mcp request fails with "task group is not initialized".
    from contextlib import AsyncExitStack
    mcp_stack = AsyncExitStack()
    if _mcp_server is not None:
        await mcp_stack.enter_async_context(_mcp_server.session_manager.run())
        log.info("MCP connector live at /mcp")
    try:
        yield
    finally:
        await mcp_stack.aclose()
        task.cancel()
        reminder_task.cancel()
        watch_task.cancel()
        await asyncio.gather(reminder_task, watch_task, return_exceptions=True)
        routines_stop.set()                               # stop claiming; a cut-off run's lease simply expires
        for worker in routine_tasks:
            worker.cancel()
        await asyncio.gather(*routine_tasks, return_exceptions=True)
        try:
            await task
        except asyncio.CancelledError:
            pass
        from app.core.http_client import close_client
        close_client()


from app.core import error_monitoring
error_monitoring.init()

app = FastAPI(
    title="Agentra API",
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
    "https://agentra.live",
    "https://www.agentra.live",
    "https://app.agentra.live",
    # the previous domain, kept until nobody has it bookmarked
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


@app.api_route("/", methods=["GET", "HEAD"])
def root():
    return {"name": "Agentra", "version": "1.0.0", "status": "running"}


#: HEAD as well as GET, and the reason is worth keeping: this route is what holds the
#: whole scheduler up.
#:
#: Every timed job - the morning briefing, the proactive review, the news sweep - runs
#: inside this process, in a loop that only ticks while the process is alive. On Render's
#: free tier the service is stopped after ~15 minutes without a request, so something has
#: to knock on the door. That something is an uptime monitor, and uptime monitors send
#: HEAD, not GET: it is the cheap way to ask "are you there" without downloading a body.
#:
#: Registered GET-only, this answered those knocks with 405 Method Not Allowed. Measured:
#: the monitor read Down for ONE MONTH AND THIRTEEN DAYS at 0.000% uptime, and because a
#: monitor that is already failing gets checked less and less often, the gaps between
#: knocks grew past Render's idle timeout. The service was asleep at 9am, the loop never
#: ticked, and no briefing was written - for six weeks, while a red dashboard nobody was
#: reading said so the whole time.
#:
#: FastAPI answers HEAD for a GET route only when told to; it does not fall back on its
#: own. So it is said here, on both routes a monitor might reasonably be pointed at.
@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    return {"success": True}


@app.get("/health/renderer")
def health_renderer():
    """Can this server draw a creative with a real browser?

    Separate from /health because it launches Chromium once (cached after). A build that
    passed while shipping no browser is how every branded image in production fell back to
    the PIL composer unnoticed - this makes that state visible from outside.
    """
    import os
    from app.services.content.html_render import renderer_available
    # Which commit is serving, so "is my fix live yet" is answerable from outside rather
    # than guessed from how long a build usually takes.
    return {"success": True, "renderer": renderer_available(),
            "version": (os.getenv("RENDER_GIT_COMMIT") or os.getenv("RAILWAY_GIT_COMMIT_SHA")
                        or _checkout_commit())[:7]}


@lru_cache(maxsize=1)
def _checkout_commit() -> str:
    """The commit this checkout is on. EC2 deploys by merging into a git checkout and sets no
    commit variable, so without this the version above was always empty there."""
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5,
                              cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).stdout.strip()
    except Exception:
        return ""


@app.get("/health/agents")
def health_agents(hours: int = 24):
    """How the agents have fared lately: tool calls, failure rate and slowest tools.

    Counts and timings only - no company ids, arguments or error text leave this endpoint.
    """
    from app.db.client import supabase
    from app.services.observability import agent_runs
    hours = max(1, min(int(hours), 168))
    since = datetime.utcfromtimestamp(time.time() - hours * 3600).isoformat() + "+00:00"
    try:
        rows = (supabase.table("agent_runs").select("tool,ok,duration_ms,agent_role")
                .gte("created_at", since).limit(20000).execute().data or [])
    except Exception as e:
        return {"success": False, "recorder": agent_runs.stats(),
                "error": "agent_runs unreadable - has migration 133 been run?" if "agent_runs" in str(e) else "query failed"}
    by_tool: dict[str, dict] = {}
    for r in rows:
        t = by_tool.setdefault(r["tool"], {"calls": 0, "failed": 0, "ms": []})
        t["calls"] += 1
        t["failed"] += 0 if r["ok"] else 1
        t["ms"].append(r["duration_ms"])
    def p95(v):
        v = sorted(v)
        return v[min(len(v) - 1, int(len(v) * 0.95))] if v else 0
    tools = sorted(({"tool": k, "calls": v["calls"], "failed": v["failed"],
                     "fail_rate": round(v["failed"] / v["calls"], 3), "p95_ms": p95(v["ms"])}
                    for k, v in by_tool.items()), key=lambda x: (-x["failed"], -x["calls"]))
    failed = sum(1 for r in rows if not r["ok"])
    return {"success": True, "hours": hours, "tool_calls": len(rows), "failed": failed,
            "fail_rate": round(failed / len(rows), 3) if rows else 0,
            "worst_tools": tools[:10], "recorder": agent_runs.stats(),
            "sentry": bool(os.getenv("SENTRY_DSN"))}


@app.get("/health/mail")
def health_mail():
    """Can this server get a mail out - and has it, since it started?

    A briefing that is written and never mailed looks, from the app, exactly like one that
    was: it is saved, it has its chat, the job ran. This says how far a mail gets from this
    machine (configured, reached, signed in - no mail is sent to find out) and how the real
    sends have fared, so "I get no mail" is answered by looking rather than by guessing.
    """
    from app.core.email import mail_route, mail_sends
    return {"success": True, **mail_route(), "since_start": mail_sends()}


# ── Agentra as an MCP server (the Claude / ChatGPT connector) ──────────────────
# Mounted at the root because OAuth discovery lives there: clients read
# /.well-known/oauth-authorization-server and /.well-known/oauth-protected-resource/mcp
# from the API host. It MUST stay the last thing in this file - a mount at "/" matches
# every path, so any route declared after it would never be reached.
from app.core.config import MCP_SERVER_ENABLED  # noqa: E402

_mcp_server = None   # read by lifespan(); stays None while the connector is off
if MCP_SERVER_ENABLED:
    try:
        from app.mcp.server import asgi_app as _mcp_asgi_app, build as _build_mcp  # noqa: E402

        _mcp_server = _build_mcp()
        app.mount("/", _mcp_asgi_app(_mcp_server))
    except Exception as _mcp_error:  # noqa: BLE001 - a broken connector must not take the API down
        _mcp_server = None
        log.error(f"MCP connector is DISABLED - failed to start: {_mcp_error}")
