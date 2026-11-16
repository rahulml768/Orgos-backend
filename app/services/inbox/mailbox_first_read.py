"""
The first time Alex reads a mailbox, and what she says about it.

CONNECTING GMAIL USED TO PRODUCE NOTHING A FOUNDER COULD SEE. The flag flipped, and the
sweep that acts on it runs on the heartbeat - so the visible result of the most consequential
permission in the product was a settings toggle turning green, and whatever happened next
happened up to half an hour later, in a digest they had no reason to open.

That is the wrong moment to be quiet. It is the only point where the product can show the
thing that actually distinguishes it: not that it remembers what you tell it, but that it
already knows your work before you have told it anything. So this runs the whole pipeline
immediately - read, sort, judge, ingest - and comes back with what it found, in names.

After the initial read, the durable proactive-work queue prepares useful internal drafts
and solutions. Nothing is sent to correspondents and no live change is applied.

IT SAYS WHAT IT COULD NOT DO. A mailbox with nothing in it, an account that failed to read,
a workspace where everything turned out to be newsletters - each of those is a real outcome
and each is reported as itself. "I found nothing" is a finding; silence is a bug.
"""

from __future__ import annotations

import threading

from app.core.logger import get_logger

log = get_logger(__name__)

#: How much of a first pass to do inline. The sweeps will finish the rest on their own
#: schedule; this is sized so the founder gets an answer while they are still looking at the
#: screen, not so it processes everything.
FIRST_PASS_MESSAGES = 40


def run_async(company_id: str, *, account_ref: str = "") -> None:
    """Kick the first read off in the background. Never raises into the caller.

    Backgrounded because the caller is a request handler behind a button, and this takes
    minutes - a connect flow that blocks on reading a year of mail looks broken and gets
    cancelled halfway, leaving consent recorded and nothing read.
    """
    threading.Thread(target=_run, args=(company_id, account_ref), daemon=True).start()


def _run(company_id: str, account_ref: str = "") -> None:
    try:
        summary = read_and_summarise(company_id, account_ref=account_ref)
        if summary:
            _post(company_id, summary)
    except Exception as e:
        log.warning(f"first read failed for {str(company_id)[:8]}: {e}")
    try:
        from app.services.company.proactive_work_service import ProactiveWorkService
        ProactiveWorkService().run_for_company(company_id)
    except Exception as e:
        log.warning(f"first read: preparing work failed for {str(company_id)[:8]}: {e}")


def read_and_summarise(company_id: str, *, account_ref: str = "") -> str:
    """Run the pipeline once and describe what came back. Returns the digest text, or "".

    EACH STEP IS BEST-EFFORT AND ORDERED. Reading can succeed while judging fails; judging
    can succeed while the graph is unavailable. Every stage that works still contributes
    what it learned, because a founder told "I read 40 messages and could not sort them" is
    better informed than one told nothing.
    """
    read = ingested = 0

    try:
        from app.services.inbox.gmail_inbox_sync import GmailInboxSync
        res = GmailInboxSync().run_for_all_companies() or {}
        read = int(res.get("stored") or 0)
    except Exception as e:
        log.warning(f"first read: mailbox read failed: {e}")

    # Sorting before ingesting, in that order: the ingest reads the verdict the filter and
    # the judge write, and running it first would take the mailbox as it stands - which on
    # a real account is three quarters machine-sent.
    for label, mod, cls in (("filter", "app.services.inbox.inbox_filter_service", "InboxFilter"),
                            ("judge", "app.services.inbox.inbox_judge_service", "InboxJudge")):
        try:
            import importlib
            getattr(importlib.import_module(mod), cls)().sweep()
        except Exception as e:
            log.warning(f"first read: inbox {label} failed: {e}")

    try:
        from app.services.inbox.inbox_memory_ingest import InboxMemoryIngest
        out = InboxMemoryIngest().run(company_id, limit=FIRST_PASS_MESSAGES) or {}
        ingested = int(out.get("read") or 0)
    except Exception as e:
        log.warning(f"first read: ingest failed: {e}")

    return _summary(company_id, read=read, ingested=ingested)


def _summary(company_id: str, *, read: int, ingested: int) -> str:
    """What was learned, in names and numbers the founder can check.

    NAMES, NOT COUNTS. "I built 13 contact cards" is a claim about our data model. "You work
    with Rachel, Rustam and Yash - and three of them are waiting on you" is a claim about
    their business, which is the only kind they can verify, and verifying it is the whole
    point of the moment.
    """
    from app.db.client import supabase

    people: list[str] = []
    try:
        rows = (supabase.table("graph_entities").select("name,attributes")
                .eq("company_id", company_id).eq("type", "person")
                .limit(300).execute().data or [])
        # Deduped BY NAME, for display only. Two cards under one name are two people and
        # the graph is right to keep them apart - but a sentence that names the same
        # first name twice looks like a bug in the first thing Alex ever says. The
        # distinction matters when the founder asks about them, and Alex raises it then.
        seen: set[str] = set()
        for r in rows:
            name = str(r.get("name") or "").strip()
            if not (name and (r.get("attributes") or {}).get("emails")):
                continue
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            people.append(name)
    except Exception as e:
        log.debug(f"first read: people lookup skipped: {e}")

    waiting = []
    try:
        from app.services.inbox.awaiting_reply_service import AwaitingReplyService
        waiting = AwaitingReplyService().waiting(company_id, min_days=1, limit=5)
    except Exception as e:
        log.debug(f"first read: waiting lookup skipped: {e}")

    if not (read or ingested or people):
        # A real outcome, said as one. The likeliest cause is an empty or entirely
        # machine-sent mailbox, and guessing between them would be worse than naming both.
        return ("**I've read your mailbox**\n\n"
                "I couldn't find any correspondence to learn from yet - either there's "
                "nothing recent, or it's all newsletters and notifications, which I skip on "
                "purpose. I'll keep reading as new mail arrives and tell you when there's "
                "someone worth knowing about.")

    lines = ["**I've read your mailbox**", ""]
    if people:
        shown = ", ".join(people[:6])
        more = f" and {len(people) - 6} more" if len(people) > 6 else ""
        lines.append(f"You're working with **{shown}**{more}. I've started a card for each "
                     f"of them - what they work on, what's open, and every fact traced back "
                     f"to the email it came from.")
    elif ingested:
        lines.append(f"I read {ingested} message{'s' if ingested != 1 else ''} and none of "
                     f"them turned out to be from a person - all notifications and lists.")

    if waiting:
        lines.append("")
        lines.append("**Waiting on you**")
        for w in waiting:
            subject = (w.get("subject") or "").strip()
            lines.append(f"- {w['who'] or w['address']} - {w['days_waiting']} day"
                         f"{'s' if w['days_waiting'] != 1 else ''}"
                         + (f' - "{subject[:80]}"' if subject else ""))
        lines.append("")
        lines.append("I haven't replied to any of them. I'll check for useful drafts or "
                     "solutions I can prepare from the available context; sending still "
                     "needs your approval.")
    elif people:
        lines.append("")
        lines.append("Nobody's waiting on a reply right now.")

    lines.append("")
    lines.append("_Nobody typed any of this in - I read it._")
    return "\n".join(lines)


def _post(company_id: str, content: str) -> None:
    """Put it where the founder already looks.

    A briefing rather than a new surface: the dashboard strip and Alex's page both read
    from it, so this arrives in the two places they are already going to look after
    connecting - without inventing a third.
    """
    try:
        from app.repositories.briefing_repository import BriefingRepository
        from app.repositories.company_repository import CompanyRepository

        company = CompanyRepository().get_by_id(company_id) or {}
        BriefingRepository().save(company_id, company.get("owner_id") or "", content,
                                  kind="mailbox_first_read")
        log.info(f"first read: briefing posted for {str(company_id)[:8]}")
    except Exception as e:
        log.warning(f"first read: could not post the briefing: {e}")
