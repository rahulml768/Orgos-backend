"""
Proactive Alex - the daily self-initiated review.

Everything else in the product waits to be asked. This does not: once a day, on the
heartbeat, Alex looks at the company's real state on his own and decides what a chief of
staff who owns the outcome would DO or RAISE today - then does the safe, reversible things
himself and posts a short digest of what he did and what still needs the founder.

Two hard rules make this safe rather than noisy or dangerous:

  Capability boundary - the pass runs with a RESTRICTED toolset (read / research / internal
  record only). It physically cannot publish, spend, send or approve, no matter what the
  model decides. That's a security scope, not a prompt request.

  Grounded and rare - Alex acts only on real signals already in the data, never invents a
  reason to act, and "nothing needs attention today" is a correct, common outcome that
  produces no post. Proactivity that pings for its own sake is worse than silence.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

# How far ahead the horizon scan looks. Wide enough that a real deadline surfaces while
# there's still time to act on it, narrow enough that it stays a short list.
HORIZON_DAYS = 14

# Read / research / internal-record tools only. Anything that leaves the company or costs
# money or publishes (delegate, propose_workflow, prepare_tool_action, review_approval,
# start_workflow, present_visually, …) is deliberately absent - the unsupervised pass must
# not be able to reach for them.
#
# Every name here must exist in CeoAgent's TOOLS; _review asserts that, because a name that
# doesn't resolve is worse than a missing tool - the prompt asks for something the model
# cannot call, and it fills the gap by inventing the answer.
SAFE_TOOLS = {
    # look
    "get_tasks", "get_approvals", "get_okrs", "get_commitments",
    "task_overview", "team_standup", "search_memory", "recall_conversations",
    "find_deliverable",
    # research (read-only external)
    "web_search", "deep_research", "analyze_competitor", "verify",
    # internal record / follow-up (all reversible, nothing leaves the company)
    "create_task", "update_task_status", "track_commitment", "resolve_commitment",
    "update_key_result", "remember_preference", "log_metric",
    "growth_insight", "forecast",
    # Move a step of something already underway. Present but `start_initiative` is not:
    # recording that known work progressed is bookkeeping, while declaring the company is
    # now embarked on something is the founder's call, and an unattended pass inventing
    # one would put a commitment nobody made at the top of every future review.
    "update_initiative",
    # The record that makes this pass capable of learning. Without it a proposal turned
    # down on Monday is made again on Tuesday in the same words, because nothing anywhere
    # links what Alex put forward to how it landed. It writes one row and reaches nobody.
    "record_suggestion",
    # produce - writes a file into the company's own Documents and nowhere else.
    # It is the one thing here that leaves something behind, and it is still fully
    # reversible: a document nobody wanted is deleted, unlike a sent email.
    "write_deliverable",
    # hand it to whoever actually does it. The pass used to create a task and stop, which
    # left a row on someone's plate and nothing moved until a human noticed - so the
    # review noticed things for a living and finished none of them.
    #
    # Safe only because the restriction TRAVELS: a specialist reached from here runs with
    # its outward tools stripped (EmployeeAgent._apply_restriction), so it can research,
    # write and record, and still cannot publish, send or spend. Without that propagation
    # this line would be the hole in the whole boundary - "the pass cannot send email" is
    # not satisfied by it asking someone who can.
    "delegate_to_specialist", "delegate_to_department",
}

#: How much work one unattended review may start. Nobody is watching, and a pass that
#: fanned out five specialists would spend real money and produce a pile of deliverables
#: for a founder who asked for none of it. One thing, done, beats five things begun.
MAX_DELEGATIONS_PER_RUN = 2

#: A step untouched this long is treated as stalled. A week clears an ordinary quiet
#: stretch - a weekend plus a busy Monday - so what is left is something that stopped.
STALE_STEP_DAYS = 7


def _days_since(timestamp, today) -> int | None:
    """How many days since a row was last touched, or None if that can't be known.

    None rather than 0 on a bad value, so a timestamp that fails to parse reads as
    "unknown" instead of as "moved today" - the second is a false reassurance about
    exactly the step most worth looking at.
    """
    try:
        return (today - datetime.fromisoformat(
            str(timestamp).replace("Z", "+00:00")).date()).days
    except Exception:
        return None

_REVIEW_PROMPT = (
    "[PROACTIVE REVIEW - no one asked you anything. You are Alex doing your own check-in on "
    "the company, the way a chief of staff who owns the outcome would first thing in the "
    "day.]\n\n"
    "The SIGNALS section below was gathered for you before this run - it is real data, "
    "already pulled, not something to re-fetch. Start from it.\n\n"
    "WHAT'S LANDING SOON is the part almost everything else misses. Each item there has a "
    "date that is close. For each one, ask the question nobody has asked yet: is this "
    "actually ready, and what would have to be true by then? If preparing for it needs work "
    "that doesn't exist yet, that IS the finding - surface it now, while there's still time, "
    "rather than after the date passes. Something being merely scheduled is not a finding; "
    "a gap between what's scheduled and what's ready is.\n\n"
    "MEASURED GOALS carries the real current value of each goal that a connected source "
    "could measure. Judge each against its target and timeframe, and if it's behind the pace "
    "it needs, raise it with the concrete moves that would close the gap. Record what moved "
    "with update_key_result. Where a goal shows as unmeasurable, say so plainly - never "
    "substitute a guess for a number nothing could measure.\n\n"
    "OUTSIDE SIGNALS is what has moved lately - competitor/industry news, changes you've "
    "tracked, our own site's health. Judge whether any is a genuine opportunity to seize or "
    "a risk emerging. Surface only the real ones, each tied to its signal, with the concrete "
    "move and an offer to set it up. A quiet day with nothing worth jumping on is fine.\n\n"
    "Then use your read tools for anything the signals don't cover - overdue or stalled tasks "
    "and who owns them, follow-ups you committed to, what memory says about a thread you're "
    "picking up. Decide what GENUINELY deserves action or the founder's attention TODAY.\n\n"
    "WHAT WE'VE PRODUCED LATELY is the shelf of real files this company already has. Read "
    "it as unfinished business, not as a receipt. Almost nothing is finished when the file "
    "is written: copy still needs the metadata that ships with it, research still needs the "
    "decision it was gathered for, a plan still needs its first step taken. For each recent "
    "piece, ask what a competent colleague would obviously do NEXT with it - and if that "
    "next thing is a document you can write from real context, write it now and say what it "
    "builds on. Use find_deliverable to read the piece properly first, and "
    "recall_conversations to see what was being attempted around it, so you continue the "
    "actual thread rather than a guess at it.\n"
    "The judgement is whether the next step is genuinely obvious and useful, not whether "
    "you can think of one - every file can have something bolted onto it, and manufacturing "
    "busywork off a finished document is its own kind of noise. Equally, never redo what is "
    "already there: restarting something the founder already worked through with you reads "
    "as not having been paying attention.\n\n"
    "A FINDING IN A DOCUMENT IS A CLAIM, NOT A FACT YOU VERIFIED THIS RUN. A report or audit "
    "on the shelf lists what it concluded when it was written - and it can be stale, or wrong, "
    "or already fixed. Do NOT turn its bullet points into a fan-out of assigned tasks. Acting "
    "on 'the audit says the site has no schema' by creating a 'add schema' task presumes the "
    "claim is still true (it may not be) and makes the founder's prioritisation and assignment "
    "decisions for them. When a produced report suggests work worth doing, SURFACE it under "
    "'Needs you' as one short proposal ('the SEO audit flagged 4 fixes - want me to queue "
    "them?'), and let the founder greenlight it. The only signals you ACT on directly are the "
    "ones gathered fresh THIS run (the SIGNALS section) - those are measured; a document's "
    "internal claims are not.\n"
    "YOU CANNOT SEE WHAT YOU CANNOT MEASURE. This pass has read/research tools only - it has "
    "NO way to inspect a website's tags, schema, sitemap, robots file, page code, ad account "
    "or any specialist-technical detail. A web search does not tell you whether a page has a "
    "canonical tag. So you must NEVER assert a specific technical finding - not 'the site lacks "
    "schema', not 'canonical tags are missing', not 'robots blocks assets', not 'orphan pages "
    "exist', not 'viewport tags are missing'. You did not check, and a claim recalled from "
    "memory or an old report may be stale, wrong, or already fixed. If something suggests a "
    "specialist area (SEO, ads, code) deserves attention, the ONLY correct move is to propose a "
    "FRESH check by that specialist - 'have Reese run a current SEO audit before the demo' - and "
    "name NO specific findings of your own. Listing unverified specifics is exactly how a wrong "
    "finding became four wrong tasks last time.\n\n"
    "For each real thing you find:\n"
    "- If it's a SAFE, reversible, internal move grounded in a signal you verified THIS run - "
    "record a decision or an observation, update a goal's progress from a measured value, log a "
    "follow-up you owe - just DO it now with your tools.\n"
    "- CREATING TASKS is not free automation: a task is assigned work with a due date that "
    "shows up on someone's plate, and its owner now gets chased about it until it is done or "
    "dropped. Only create one when the founder clearly wants that work AND you know the right "
    "owner. Never fan a report's findings into several tasks, never guess an owner for "
    "specialised work (SEO/ads/code do not go to whoever is free - they go to that specialist "
    "or nobody), and never set a due date the founder did not ask for.\n"
    "  A task nobody asked for is worse than no task: it sits on a real person's list, it "
    "makes the overdue count wrong, and it teaches them that the list is noise. So when you "
    "are not certain, propose it under 'Needs you' instead - one line the founder can say yes "
    "to. Proposing costs them a glance; creating costs them a chore.\n"
    "- If what's actually needed is a DOCUMENT - the founder would have to sit down and "
    "write it themselves before the date lands, and you have enough real context to draft "
    "it - write it now with write_deliverable, finished, not an outline. That is the whole "
    "point of you doing this unasked: they wake up to a draft to react to instead of a "
    "reminder to go do it. One document at most per run, only when it's genuinely needed, "
    "and say what you assumed while writing it. A memo nobody asked for and nobody needs is "
    "noise with a filename.\n"
    "- If the right move is WORK a specialist does - a draft, a piece of research, an "
    "analysis - you may hand it over now instead of writing a task about it. That is the "
    "difference between a review that notices things and one that finishes them. Two "
    "conditions, both hard: the founder's intent must already be clear from something real "
    "(a date landing, a goal off pace, a thing they asked for earlier), and whoever you hand "
    "it to inherits your limits - they can research, write and record, and they cannot "
    "publish, send or spend. So delegate the DRAFT, never the delivery. You may start at "
    "most a couple of things in one unattended pass; anything beyond that goes under 'Needs "
    "you', because a founder who wakes up to five surprise deliverables did not get a chief "
    "of staff, they got a mess.\n"
    "- If it would go OUTSIDE the company, cost money, publish, send, or approve something - "
    "you must NOT do it here (you don't have those tools right now, on purpose), and neither "
    "can anyone you hand it to. Note it as something that needs the founder, so they can "
    "green-light it.\n\n"
    "GROUND EVERYTHING in the real signals. Never invent a REASON to act, never manufacture "
    "a pattern from thin evidence, and do not act on something you already handled. Most "
    "days the honest answer is that little or nothing needs attention - if so, say exactly "
    "that.\n\n"
    "Grounding is about the reason, not about staying vague. Once a signal is real, advice "
    "that's too hedged to act on is its own failure - go concrete. If getting concrete means "
    "filling a gap the data doesn't cover, you may fill it, on one condition: SAY SO. Every "
    "such gap goes in the *Assumed* line, in plain words, so the founder can correct it in "
    "one glance. What you must never do is let something you supplied read as something you "
    "measured - an assumption stated is useful, an assumption disguised as a fact is a lie.\n\n"
    "End with a SHORT digest, in your own voice, these labelled parts and nothing else:\n"
    "• *Did* - what you actually did just now (only real tool results; omit if none).\n"
    "• *Next* - the forward plan: the sequenced moves you would make from here, each tied to "
    "a real item (a dated thing landing soon, a goal off pace, a signal that moved) and "
    "concrete enough to act on - who does what, and by when relative to the date that forces "
    "it. This is the part a founder actually reads a chief-of-staff for: not what happened, "
    "but what you'd do about it next. Build it ONLY from real items in the signals and your "
    "tool results - never sketch a roadmap by inventing milestones, metrics or products the "
    "data doesn't show. If nothing real is queued, omit this rather than manufacture a plan.\n"
    "  Where THE RUN-UP is present, follow its rungs - today, then tomorrow, then the rest "
    "of the week, then what that sets up. A founder needs to see the order things have to "
    "happen in, and the order is the whole content of a plan: naming only today produces a "
    "to-do list, naming only the milestone produces a wish. Do not re-sort the rungs or "
    "move an item between them - the dates were computed, and a bucket that looks right is "
    "worth nothing if the item is in the wrong one.\n"
    "• *Needs you* - the few things that need the founder, each with the one decision you're "
    "asking for (omit if none).\n"
    "  Call record_suggestion once for EVERY item you put here, as you write it, one line "
    "each. This is not paperwork - it is the only reason you will ever get better at this. "
    "Nothing else in the system records what YOU proposed or what they answered, so an "
    "unrecorded suggestion the founder rejects will be made again next week in the same "
    "words, and the week after. If record_suggestion comes back saying they already turned "
    "it down, take it out of the digest: that is the mechanism working, not an error.\n"
    "• *Assumed* - anything you filled in that the data didn't give you (omit if none - and "
    "if you assumed nothing, that's the best outcome, not a missing section).\n"
    "If there is genuinely nothing worth any of them, reply with exactly: NOTHING_TO_REPORT"
)


_WEEKLY_PROMPT = (
    "[WEEKLY REVIEW - no one asked. It's the end of the week and you, as chief of staff, are "
    "writing the review the founder reads to know where the company stands and what matters "
    "next week. Pull the real picture with your tools before you write; do not eyeball it.]\n\n"
    "The SIGNALS section below was gathered before this run - measured goal values, what's "
    "landing in the next two weeks, and what has moved outside. It is real; start there. "
    "Then fill in the rest with your own tools: task_overview and get_okrs for where things "
    "stand, team_standup to hear what each department actually did.\n\n"
    "Then write the review as a clear, skimmable brief with EXACTLY these sections (use a "
    "bold heading for each; drop a section only if it is genuinely empty):\n"
    "*1. Company summary* - 2-3 lines: the real state of the business this week - momentum, "
    "where goals actually stand (cite the measured numbers), the single most important thing.\n"
    "*2. Department reports* - one tight line per active team on what they did / where they "
    "are, from the standup. Only teams that exist.\n"
    "*3. Risks* - real risks surfacing now (a goal off pace, a stalled thread, something from "
    "the scan). Each with why it matters. Omit if genuinely none.\n"
    "*4. Opportunities* - real openings worth taking, each tied to its signal and the move it "
    "implies. Omit if none.\n"
    "*5. Next week's priorities* - the 3-5 things that should actually get done next week, in "
    "priority order, each concrete and owned. Anything dated in WHAT'S LANDING SOON falls "
    "inside next week - if it isn't ready, preparing for it belongs here.\n"
    "*6. Assumed* - anything you filled in that the data didn't give you, in plain words. "
    "Omit if you assumed nothing.\n\n"
    "Keep it tight and real - a founder skims this. Every number comes from the signals or a "
    "tool call this run. No filler, no placeholders. You may fill a gap to keep the advice "
    "concrete, but then it goes in *Assumed* - never let something you supplied read as "
    "something you measured."
)


class ProactiveService:

    def __init__(self) -> None:
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.memory_repository import MemoryRepository
        self._companies = CompanyRepository()
        self._memory = MemoryRepository()

    # ── Entry points ───────────────────────────────────────────────────────────

    def run_for_all_companies(self, briefing_hour: int | None = None) -> dict:
        """One pass over every workspace, each on its own clock.

        `briefing_hour` is checked per company rather than once by the caller: the whole
        point of a morning check-in is that it arrives in the morning, and one server hour
        is morning for exactly one part of the world.
        """
        totals = {"ran": 0, "posted": 0, "skipped": 0, "not_yet": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"proactive: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid or not self._enabled(cid):
                continue
            if briefing_hour is not None and not self.due_now(cid, briefing_hour, company=c):
                totals["not_yet"] += 1
                continue
            try:
                r = self.run_for_company(cid, company=c)
                totals["ran"] += 1
                totals["posted"] += 1 if r.get("posted") else 0
                totals["skipped"] += 1 if r.get("skipped") else 0
            except Exception as e:
                log.warning(f"proactive run failed for {cid}: {e}")
        return totals

    def run_for_company(self, company_id: str, *, company: dict | None = None,
                        force: bool = False) -> dict:
        if not force and self._already_ran_today(company_id):
            return {"skipped": True, "reason": "already ran today"}
        company = company or self._companies.find_one(id=company_id)
        if not company:
            return {"skipped": True, "reason": "no company"}

        # Retire proposals nobody ever answered, BEFORE the signals are gathered - so this
        # run sees the same list the founder does, and does not treat something they have
        # quietly moved past as still live.
        #
        # Deterministic on purpose. Asking the model whether a founder's silence meant no
        # would produce a confident answer to a question that has no evidence behind it;
        # elapsed time is the only honest signal here, and `ignored` says exactly what is
        # known - this did not land - without pretending to know why.
        try:
            from app.repositories.suggestion_repository import SuggestionRepository
            aged = SuggestionRepository().age_out_unanswered(company_id)
            if aged:
                log.info(f"proactive[{company_id[:8]}]: {aged} suggestion(s) went unanswered")
        except Exception as e:
            log.debug(f"suggestion ageing skipped: {e}")

        # The pass now reads the shelf of produced work and follows threads into it
        # (find_deliverable, recall_conversations) before it decides anything, so it
        # needs the same room the weekly review gets. With the default budget it spent
        # every round gathering and had none left to write the digest.
        digest, actions = self._review(company, max_iterations=9)
        # Record the run regardless, so a restart doesn't re-trigger it the same day.
        self._mark_ran(company_id)

        clean = (digest or "").strip()
        if not clean or "NOTHING_TO_REPORT" in clean.upper():
            log.info(f"proactive[{company_id[:8]}]: nothing to report ({len(actions)} tool calls)")
            return {"posted": False, "skipped": False, "did_nothing": True}
        # A run that hit its iteration ceiling ends in an apology addressed to someone
        # who is mid-conversation. Nobody is: this is unprompted mail. Delivering it
        # would ask the founder to "tell me to continue" about a thread they never
        # started, so treat exhaustion as a failed run and stay silent.
        if self._is_truncated(clean):
            log.warning(f"proactive[{company_id[:8]}]: ran out of iterations, not delivering "
                        f"({len(actions)} tool calls)")
            return {"posted": False, "skipped": False, "truncated": True}
        # A pass that called no tools looked at nothing. Whatever it wrote came from the
        # prompt alone, so it cannot be a finding - and the model fills that void with a
        # cheerful sign-off rather than silence. Mailing "all set, anything else?" to
        # someone who did not ask anything is worse than sending nothing at all.
        if not actions:
            log.warning(f"proactive[{company_id[:8]}]: no tool calls made, not delivering")
            return {"posted": False, "skipped": False, "empty_run": True}

        self._deliver(company_id, company, clean)
        log.info(f"proactive[{company_id[:8]}]: posted digest ({len(actions)} tool calls)")
        return {"posted": True, "digest": clean}

    # ── Core ───────────────────────────────────────────────────────────────────

    def _review(self, company: dict, prompt: str = _REVIEW_PROMPT,
                *, max_iterations: int | None = None) -> tuple[str, list]:
        from app.agents.ceo_agent import CeoAgent, TOOLS
        # Catch allowlist drift at the point of use: a SAFE_TOOLS name with no matching
        # tool silently promises the model a capability it doesn't have.
        real = {t.get("function", {}).get("name") for t in TOOLS}
        missing = SAFE_TOOLS - real
        if missing:
            log.warning(f"proactive: SAFE_TOOLS names not in TOOLS: {sorted(missing)}")

        agent = CeoAgent(company["id"])
        # The capability boundary: this run can only see safe tools.
        agent._tools_override = SAFE_TOOLS
        # Reasoning effort is deliberately NOT raised here. It looks like the obvious
        # win - nobody is waiting on a daily review, so let it think - but gpt-oss draws
        # its thinking from the same budget as its answer, and a tool-calling turn's
        # budget is sized for a tool call. Measured: "high" returned finish=length with
        # zero tool calls and no text, and the run mailed out a content-free pleasantry.
        # The default already reasons plenty here; the ceiling is the budget, not effort.
        # A comprehensive pass (weekly review) gathers several signals before writing,
        # so it needs more tool rounds than a normal turn.
        if max_iterations:
            agent._max_iterations_override = max_iterations
        # How much work one unattended pass may START. Enforced in code rather than asked
        # for in the prompt, because "don't start too much" is exactly the kind of
        # instruction a model follows on most runs and not on the expensive one.
        agent._max_delegations = MAX_DELEGATIONS_PER_RUN
        try:
            reply, actions = agent.run(company, history=[],
                                       user_message=prompt + self._signals(company["id"]))
            return reply or "", actions or []
        except Exception as e:
            log.warning(f"proactive review failed: {e}")
            return "", []

    @staticmethod
    def _is_truncated(digest: str) -> bool:
        """Did the run stop because it ran out of tool rounds rather than finishing?

        Matched on the agent's own exhaustion phrasing. Kept narrow and anchored to the
        opening, so a digest that merely discusses running out of something is unaffected.
        """
        return digest.lstrip().lower().startswith("that took more steps than expected")

    # ── Signals (gathered in Python, before the model runs) ────────────────────

    def _signals(self, company_id: str) -> str:
        """Real data pulled deterministically and handed to the model as fact.

        These three could each have been a tool, left for the model to remember to call.
        They aren't, for two reasons. A pass that must NOTICE something unprompted can't
        depend on the model choosing to go look - the horizon in particular only works if
        it arrives unasked. And measuring a goal or reading the news costs nothing in
        judgement, so spending a tool round on it just buys fewer rounds for the thinking
        that actually needs them.
        """
        blocks = [b for b in (self._initiatives(company_id),
                              self._at_risk(company_id),
                              self._plan_ladder(company_id),
                              self._horizon(company_id),
                              self._measured_goals(company_id),
                              self._outside(company_id),
                              self._recent_work(company_id),
                              self._already_refused(company_id)) if b]
        if not blocks:
            return ("\n\n=== SIGNALS ===\nNothing dated is coming up, no goal could be "
                    "measured, and nothing has moved outside. That is a real result, not a "
                    "gap to fill - work from your own read tools, and a quiet answer is fine.")
        return "\n\n=== SIGNALS (real, gathered just now) ===\n" + "\n\n".join(blocks)

    def _initiatives(self, company_id: str) -> str:
        """What the company is in the middle of - the thing every other signal is ABOUT.

        Deliberately first in the section. The other blocks describe the company as it is
        today, and a review built only from those can compare the company against itself
        and nothing else - which is why it could only ever react. An initiative supplies
        the one thing needed to get ahead of a problem: a state the company is supposed to
        be reaching, so a step that has quietly stopped is visible as a gap BEFORE the date
        that exposes it, rather than after.

        Days-since-moved is computed here rather than described to the model, because "has
        this been sitting untouched for eleven days" is arithmetic, and arithmetic asked of
        a model comes back plausible instead of correct.
        """
        try:
            from app.repositories.initiative_repository import InitiativeRepository
            rows = InitiativeRepository().with_steps(company_id)
        except Exception as e:
            log.debug(f"initiative signal skipped: {e}")
            return ""
        if not rows:
            return ""

        today = datetime.now(timezone.utc).date()
        out: list[str] = []
        for it in rows:
            head = f"▸ {it.get('name')}"
            days = it.get("days_left")
            if days is not None:
                head += (f" - target {it.get('target_date')} ({days} days away)"
                         if days >= 0
                         else f" - TARGET PASSED {abs(days)} days ago and it is still open")
            head += f" - {it.get('done_count', 0)}/{it.get('step_count', 0)} steps done"
            if it.get("outcome"):
                head += f"\n    done means: {str(it['outcome'])[:220]}"
            out.append(head)

            for s in it.get("steps") or []:
                if s.get("status") == "done":
                    continue
                stale = _days_since(s.get("updated_at"), today)
                bits = [f"    [{s.get('id')}] {str(s.get('title') or '')[:140]}",
                        f"({s.get('status')}"]
                if stale is not None and stale >= STALE_STEP_DAYS:
                    bits.append(f", untouched {stale}d")
                bits.append(")")
                line = bits[0] + " " + "".join(bits[1:])
                if s.get("blocked_reason"):
                    line += f" - stuck on: {str(s['blocked_reason'])[:160]}"
                out.append(line)

        return (
            "WHAT WE'RE IN THE MIDDLE OF - live initiatives with their real step state:\n"
            + "\n".join(out)
            + "\n  Read every other signal below AGAINST these. This is what makes the "
            "difference between reporting the company back to the founder and actually "
            "running something: a date landing soon matters because of which step it "
            "threatens, and an unfinished step matters because of the date coming for it. "
            "A step untouched for a week or more, or one that is blocked, is worth more "
            "than anything else here - that is the thing that will be a crisis later and "
            "is only a sentence today. Where you learn from a tool result that a step "
            "actually moved, that is a real finding: say so in *Did*."
        )

    def _at_risk(self, company_id: str) -> str:
        """Dated work standing behind something that has stopped.

        This is the block the whole dependency graph exists for. A blocked step and an
        upcoming date were both already visible, each on its own, and separately neither is
        a finding - a stuck step with nothing behind it is just stuck, and a scheduled
        thing with a clear run-up is just scheduled. The finding lives at the intersection,
        and the intersection is invisible in any per-item view of the same rows. That is
        why a founder can be looking at a full status board and still be surprised.

        Computed, not judged. Asked whether a meeting is at risk, a model answers
        confidently either way and nothing distinguishes the two answers; a graph walk
        returns the chain it walked, which a founder can check in a glance. So the model is
        handed the risk and asked only what to DO about it - never whether it is real.
        """
        try:
            from app.repositories.initiative_repository import InitiativeRepository
            from app.services import initiative_graph
            steps = InitiativeRepository().all_active_steps(company_id)
        except Exception as e:
            log.debug(f"risk signal skipped: {e}")
            return ""
        if not steps:
            return ""

        today = datetime.now(timezone.utc).date()
        findings = initiative_graph.at_risk(steps, today, _days_since)
        if not findings:
            return ""

        lines: list[str] = []
        for f in findings[:6]:
            cause, target = f["cause"], f["at_risk"]
            why = (f"blocked - {str(cause.get('blocked_reason'))[:120]}"
                   if cause.get("status") == "blocked" and cause.get("blocked_reason")
                   else ("blocked" if cause.get("status") == "blocked"
                         else f"untouched {f['cause_idle_days']}d"))
            when = ("OVERDUE by " + str(abs(f["days_to_due"])) + "d"
                    if f["days_to_due"] < 0 else f"in {f['days_to_due']}d")
            # Only worth printing when something sits BETWEEN the two - otherwise the
            # "chain" is just the at-risk item repeated back.
            via = f.get("via") or []
            route = (" → ".join(str(s.get("title") or "")[:60] for s in via)
                     if len(via) > 1 else "")

            line = (f"⚠ {str(target.get('title') or '')[:120]}"
                    f" ({target.get('initiative_name')}, due {f['due']}, {when})"
                    f"\n    is waiting on: {str(cause.get('title') or '')[:120]} - {why}")
            if route:
                line += f"\n    chain: {route}"

            end = f.get("furthest")
            if end:
                line += (f"\n    and behind it: {str(end['at_risk'].get('title') or '')[:120]}"
                         f" ({end['at_risk'].get('initiative_name')}, due {end['due']},"
                         f" in {end['days_to_due']}d)")
            lines.append(line)

        return (
            "AT RISK - dated work sitting behind something that has stopped:\n"
            + "\n".join(lines)
            + "\n  These were computed from the dependency graph, not inferred - the chain "
            "shown is the real one, so state it as fact and do not re-argue whether the "
            "risk exists. What IS yours to judge is what to do: the useful move is almost "
            "always on the CAUSE rather than on the thing at risk, because the date at the "
            "end cannot move until the step in front of it does. Say the consequence in "
            "one line - what slips, and by when - and propose the single unblocking action, "
            "naming who it needs. Where the cause is blocked on a person outside the "
            "company, the move is to chase them, and it needs the founder."
        )

    def _plan_ladder(self, company_id: str) -> str:
        """Everything dated, grouped into today / tomorrow / this week / beyond.

        The horizon was a flat list sorted by date. Sorted is not planned: it reads as one
        undifferentiated run of deadlines and leaves "so what do I do today" for the reader
        to work out, which is the exact work they wanted done for them.

        Bucketing is arithmetic, so Python does it. A model asked to group its own output
        by time produces buckets that look right and puts things in the wrong ones, and
        because the labels are confident the error is invisible.
        """
        try:
            from app.repositories.initiative_repository import InitiativeRepository
            from app.services import initiative_graph
            steps = InitiativeRepository().all_active_steps(company_id)
        except Exception as e:
            log.debug(f"plan ladder skipped: {e}")
            return ""

        items = [{
            "due": s.get("due_date"),
            "label": f"{str(s.get('title') or '')[:120]} [{s.get('initiative_name')}]"
                     + (f" - {s.get('status')}" if s.get("status") != "pending" else ""),
        } for s in steps if s.get("due_date") and s.get("status") != "done"]
        if not items:
            return ""

        today = datetime.now(timezone.utc).date()
        rungs = initiative_graph.ladder(items, today)
        if not rungs:
            return ""

        body = "\n".join(
            f"  {name}:\n" + "\n".join(f"    - {r['label']}" for r in rows)
            for name, rows in rungs
        )
        return (
            "THE RUN-UP - initiative steps by when they are actually due:\n" + body
            + "\n  Build *Next* on this ladder rather than as a flat list, and keep the "
            "same order: what today makes possible, what it unblocks tomorrow, what that "
            "sets up for the week. A plan that names only today is a to-do list; a plan "
            "that names only the milestone is a wish. Anything OVERDUE here is the first "
            "thing to speak to - it is already costing something."
        )

    def _already_refused(self, company_id: str) -> str:
        """Ideas the founder has already turned down.

        Without this the pass has no way to know, and a suggestion declined on Monday is
        raised again on Tuesday in the same words - which is the fastest way to teach a
        founder that the digest is not worth reading. Their stated reason is carried too,
        because it names the thing that would have to change for the answer to differ.
        """
        try:
            from app.repositories.suggestion_repository import SuggestionRepository
            rows = SuggestionRepository().rejected(company_id, limit=12)
        except Exception as e:
            log.debug(f"refused-suggestion signal skipped: {e}")
            return ""
        if not rows:
            return ""

        lines = "\n".join(
            f"✗ {str(r.get('suggestion'))[:200]}"
            + (f"\n    they said: {str(r['outcome_note'])[:200]}"
               if r.get("outcome_note") else "")
            for r in rows
        )
        return (
            "ALREADY TURNED DOWN - you have put these to them and they said no:\n"
            + lines
            + "\n  Do not raise any of these again, and do not raise a reworded version of "
            "one. Where they gave a reason, that reason names what would have to have "
            "CHANGED - if a signal above shows it genuinely has, then say which part "
            "changed in the same breath, because that is a new proposal and not a repeat. "
            "Otherwise, silence on these is the right answer."
        )

    def _horizon(self, company_id: str) -> str:
        """Everything with a date attached that lands within HORIZON_DAYS.

        Purely structural - it asks "does this have a date, and is that date close",
        never what the thing is about. A launch, a board meeting, a renewal and a demo
        day all surface the same way, so nothing has to be anticipated in advance to be
        caught, and there is no vocabulary to keep updating.
        """
        now = datetime.now(timezone.utc)
        cutoff = (now + timedelta(days=HORIZON_DAYS)).date()
        today = now.date()
        lines: list[str] = []

        # Dated events pulled out of conversation as they were mentioned.
        try:
            from app.repositories.temporal_repository import TemporalRepository
            for e in TemporalRepository().upcoming(company_id, days=HORIZON_DAYS):
                when = str(e.get("observed_at") or "")[:10]
                lines.append(f"- {when} ({self._in_days(when, today)}): "
                             f"{e.get('subject')} - {(e.get('detail') or '')[:180]}")
        except Exception as e:
            log.debug(f"horizon events skipped: {e}")

        # Follow-ups Alex owes, due soon or already past due.
        try:
            from app.repositories.commitment_repository import CommitmentRepository
            for c in CommitmentRepository().get_open(company_id, limit=25):
                due = str(c.get("due_date") or "")[:10]
                if not due or not self._within(due, cutoff):
                    continue
                lines.append(f"- {due} ({self._in_days(due, today)}): [your follow-up] "
                             f"{(c.get('description') or '')[:180]}")
        except Exception as e:
            log.debug(f"horizon commitments skipped: {e}")

        # Work already on the books with a deadline in the window.
        try:
            from app.repositories.task_repository import TaskRepository
            for t in TaskRepository().get_by_company(company_id) or []:
                if t.get("status") in ("done", "completed", "cancelled"):
                    continue
                due = str(t.get("due_date") or "")[:10]
                if not due or not self._within(due, cutoff):
                    continue
                lines.append(f"- {due} ({self._in_days(due, today)}): [task] "
                             f"{(t.get('title') or '')[:180]}")
        except Exception as e:
            log.debug(f"horizon tasks skipped: {e}")

        if not lines:
            return ""
        lines.sort()
        return ("WHAT'S LANDING SOON (next %d days):\n" % HORIZON_DAYS) + "\n".join(lines[:20])

    @staticmethod
    def _within(iso_date: str, cutoff) -> bool:
        """True for anything up to `cutoff` - including dates already past, because an
        overdue deadline is more urgent than an approaching one, not less."""
        try:
            from datetime import date
            return date.fromisoformat(iso_date) <= cutoff
        except Exception:
            return False

    @staticmethod
    def _in_days(iso_date: str, today) -> str:
        try:
            from datetime import date
            d = (date.fromisoformat(iso_date) - today).days
        except Exception:
            return "date unclear"
        if d < 0:
            return f"{-d}d OVERDUE"
        return "today" if d == 0 else ("tomorrow" if d == 1 else f"in {d}d")

    def _measured_goals(self, company_id: str, limit: int = 4) -> str:
        """Real current values for active key results, from whatever source is connected.
        Capped - measuring resolves a source and pulls an API per goal, and a daily pass
        shouldn't spend more than a few of those."""
        try:
            from app.repositories.okr_repository import OkrRepository
            from app.services.goal_measurement_service import GoalMeasurementService
            svc = GoalMeasurementService()
            lines: list[str] = []
            for obj in OkrRepository().get_okrs(company_id, "active"):
                for kr in (obj.get("key_results") or []):
                    if len(lines) >= limit:
                        break
                    title = (kr.get("title") or "").strip()
                    if not title:
                        continue
                    r = svc.measure(company_id, title, unit=kr.get("unit") or "")
                    target = kr.get("target_value")
                    tgt = f", target {target}{(' ' + kr['unit']) if kr.get('unit') else ''}" if target is not None else ""
                    if r.get("measured"):
                        lines.append(f"- {title}: NOW {r['value']}{(' ' + kr['unit']) if kr.get('unit') else ''}"
                                     f"{tgt} (via {r.get('source')}; recorded value was "
                                     f"{kr.get('current_value')})")
                    else:
                        lines.append(f"- {title}: NOT MEASURABLE - {r.get('note') or r.get('reason')}"
                                     f"{tgt} (last recorded {kr.get('current_value')})")
            return "MEASURED GOALS (live values, do not re-estimate):\n" + "\n".join(lines) if lines else ""
        except Exception as e:
            log.debug(f"goal measurement skipped: {e}")
            return ""

    def _recent_work(self, company_id: str, limit: int = 8) -> str:
        """What the company has actually PRODUCED lately.

        The other three blocks all look outward or at the calendar, which left the most
        obvious material invisible: a draft written on Tuesday that nothing has happened
        to since. Finished work is the strongest signal a chief of staff has, because it
        is the only one that already carries the founder's intent - they asked for it.
        A piece of work with no follow-up is either a next step nobody took, or a thing
        that quietly died; both are worth a sentence.

        Gathered here rather than left to find_deliverable, for the same reason as the
        horizon: noticing cannot depend on the model remembering to go and look.
        """
        try:
            from app.services.research_deliverable_service import ResearchDeliverableService
            rows = ResearchDeliverableService().list_recent(company_id, limit=limit)
        except Exception as e:
            log.debug(f"recent work gather skipped: {e}")
            return ""
        if not rows:
            return ""
        lines = [f"- {r.get('created')}: {r.get('title')} "
                 f"[{r.get('report_type')}, id {r.get('report_id')}]"
                 for r in rows]
        return "WHAT WE'VE PRODUCED LATELY (real files, already on the shelf):\n" + "\n".join(lines)

    def _outside(self, company_id: str) -> str:
        """News, tracked changes and site health - what has actually moved lately."""
        try:
            from app.services.opportunity_service import OpportunityService
            sig = OpportunityService().gather(company_id) or {}
        except Exception as e:
            log.debug(f"opportunity gather skipped: {e}")
            return ""
        lines: list[str] = []
        for n in (sig.get("news") or [])[:6]:
            lines.append(f"- [news] {n.get('title')} ({n.get('source')}) - {(n.get('summary') or '')[:160]}")
        for c in (sig.get("tracked_changes") or [])[:8]:
            lines.append(f"- [changed] {c.get('subject')}: {(c.get('detail') or '')[:160]}")
        site = sig.get("site_health")
        if site:
            issues = ", ".join(f"{o.get('issue')} (+{o.get('savings_ms')}ms)"
                               for o in (site.get("top_opportunities") or [])[:3])
            lines.append(f"- [our site] {site.get('url')} - performance "
                         f"{site.get('performance_score')}/100, LCP {site.get('lcp')}, "
                         f"CLS {site.get('cls')}" + (f"; fixable: {issues}" if issues else ""))
        return "OUTSIDE SIGNALS (what moved lately):\n" + "\n".join(lines) if lines else ""

    def _deliver(self, company_id: str, company: dict, digest: str,
                 header: str = ":sunrise: *Zavorik AI - proactive check-in*\n\n",
                 *, subject: str = "Zavorik AI - your proactive check-in") -> None:
        # Slack, the in-app briefing and the founder's inbox - all three, each independent
        # of the others. Shared with the meeting passes so a second kind of unprompted
        # digest cannot quietly ship reaching fewer places than this one.
        from app.services.digest_delivery import deliver
        deliver(company_id, company, digest, header=header, subject=subject)

    # ── Weekly review (autonomous Friday meeting) ──────────────────────────────

    def run_weekly_for_all_companies(self) -> dict:
        totals = {"ran": 0, "posted": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"weekly: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid or not self._enabled(cid):
                continue
            try:
                r = self.run_weekly_for_company(cid, company=c)
                totals["ran"] += 1
                totals["posted"] += 1 if r.get("posted") else 0
            except Exception as e:
                log.warning(f"weekly run failed for {cid}: {e}")
        return totals

    def run_weekly_for_company(self, company_id: str, *, company: dict | None = None,
                               force: bool = False) -> dict:
        if not force and self._already_ran_this_week(company_id):
            return {"skipped": True, "reason": "already ran this week"}
        company = company or self._companies.find_one(id=company_id)
        if not company:
            return {"skipped": True, "reason": "no company"}

        # Reflect first - synthesise fresh cross-memory insights so the review (and every
        # reply after) draws on the bigger picture, not just this week's rows.
        try:
            from app.services.reflection_service import ReflectionService
            ReflectionService().reflect(company_id)
            from app.agents.ceo_agent import _invalidate_snapshot
            _invalidate_snapshot(company_id)
        except Exception as e:
            log.debug(f"weekly reflection skipped: {e}")

        digest, actions = self._review(company, _WEEKLY_PROMPT, max_iterations=9)
        self._mark_ran_week(company_id)
        clean = (digest or "").strip()
        if not clean:
            return {"posted": False, "did_nothing": True}
        self._deliver(company_id, company, clean,
                      header=":calendar_spiral: *Zavorik AI - Weekly Review*\n\n",
                      subject="Zavorik AI - your Weekly Review")
        log.info(f"weekly[{company_id[:8]}]: posted review ({len(actions)} tool calls)")
        return {"posted": True, "digest": clean}

    # ── Guards / dedupe ────────────────────────────────────────────────────────

    def _enabled(self, company_id: str) -> bool:
        """Respect the same monitoring opt-out the heartbeat already honours."""
        try:
            from app.services.guardrail_service import GuardrailService
            g = GuardrailService().get_guardrails(company_id)
            return bool(g.get("monitoring_enabled", True))
        except Exception:
            return True

    def _today(self, company_id: str | None = None) -> str:
        """Today where the COMPANY is, not where the server is.

        The dedupe key and the delivery hour have to agree on which day it is. Keyed on
        UTC, a run at 23:00 in Asia/Kolkata marks itself against tomorrow and then runs
        again a few hours later - the founder gets two check-ins, one of them at 4am.
        """
        if not company_id:
            return datetime.now(timezone.utc).date().isoformat()
        from app.services.company_clock import local_date

        return local_date(company_id)

    def due_now(self, company_id: str, hour: int, *, company: dict | None = None) -> bool:
        """Has this company's own morning reached the briefing hour?

        The heartbeat used to ask this once, of the server clock, for everybody. A founder
        in Asia/Kolkata got their morning check-in at half past one in the afternoon.
        """
        from app.services.company_clock import is_past_local_hour

        return is_past_local_hour(company_id, hour, company=company)

    def _already_ran_today(self, company_id: str) -> bool:
        try:
            rows = self._memory.get_by_type(company_id, "proactive_run", limit=1)
            return bool(rows) and (rows[0].get("content") or "").strip() == self._today(company_id)
        except Exception:
            return False

    def _mark_ran(self, company_id: str) -> None:
        try:
            self._memory.save(company_id, "proactive_run", title=None,
                              content=self._today(company_id), source="proactive")
        except Exception as e:
            log.debug(f"proactive mark_ran skipped: {e}")

    def _this_week(self) -> str:
        y, w, _ = datetime.now(timezone.utc).isocalendar()
        return f"{y}-W{w:02d}"

    def _already_ran_this_week(self, company_id: str) -> bool:
        try:
            rows = self._memory.get_by_type(company_id, "weekly_review_run", limit=1)
            return bool(rows) and (rows[0].get("content") or "").strip() == self._this_week()
        except Exception:
            return False

    def _mark_ran_week(self, company_id: str) -> None:
        try:
            self._memory.save(company_id, "weekly_review_run", title=None,
                              content=self._this_week(), source="proactive")
        except Exception as e:
            log.debug(f"weekly mark_ran skipped: {e}")
