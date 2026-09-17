"""Meeting-aware Alex - the two moments either side of a meeting.

The daily check-in already notices that something is *dated*. What it cannot do is arrive at
the right moment: a brief about a 4pm call is worth reading at 2pm and worth nothing at 9am,
and by 9am tomorrow the meeting has happened. So this runs on every heartbeat tick rather
than once a day, and each pass is anchored to a meeting rather than to the clock.

  BEFORE - an hour or two out, Alex reads who is coming, what we already know about them,
  and what is still open with them, then writes the page the founder wishes someone had put
  in front of them on the way in.

  AFTER  - once it is over, the follow-up nobody does: what did we agree, and who owes what.

Three rules keep this from becoming the feature people mute:

  A meeting is with PEOPLE. An event with no attendee but the owner is a block of focus
  time, not a meeting, and briefing someone on their own calendar entry is the purest form
  of noise. Those are already covered by the daily pass's horizon scan.

  A BRIEF THAT RESTATES THE INVITE IS WORSE THAN SILENCE. The founder can read the invite.
  If we know nothing about these people and nothing is open with them, the honest output is
  nothing at all, and the prompt says so in those words.

  NOTHING IS INVENTED. The after pass in particular runs with NO transcript - we were not in
  the room. It may ask what came out of the meeting; it may never say what came out of the
  meeting. That distinction is the whole difference between a chief of staff and a liar.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.scheduling.meeting_audience import TEAM, classify

log = get_logger(__name__)

#: How far ahead to look for meetings to brief. Must stay comfortably wider than the
#: heartbeat interval (30 min) or a meeting can start inside the gap between two ticks and
#: never be seen. The per-meeting dedupe is what stops the overlap sending four copies.
LEAD_MINUTES = 120

#: Last-resort length, for a row that carries neither a real end time nor a duration - a
#: meeting synced before `metadata.ends_at` existed, or one typed in by hand. Deliberately
#: on the long side: nudging someone who is still in the room is worse than nudging late.
DEFAULT_MEETING_MINUTES = 45

#: The follow-up window, measured from the assumed end. The floor gives them room to walk
#: out and think; the ceiling means a meeting missed while the process was down stays missed
#: rather than resurfacing two days later as a question about something long forgotten.
FOLLOWUP_MIN_MINUTES = 45
FOLLOWUP_MAX_MINUTES = 8 * 60

#: Per company, per tick. A brief is a full agent run, so a founder with a wall-to-wall
#: Tuesday must not turn into twenty of them at once.
MAX_BRIEFS_PER_TICK = 3
MAX_FOLLOWUPS_PER_TICK = 3

#: Attendees we gather history for. Past this, a "meeting" is a webinar and the useful
#: context is the subject, not the guest list.
MAX_ATTENDEES = 6

#: Dedupe markers. Content is the calendar row id, matched exactly.
PREP_MARKER = "meeting_prep_sent"
FOLLOWUP_MARKER = "meeting_followup_sent"

#: How far back the marker scan reads. Comfortably more meetings than a company holds in the
#: weeks these markers stay relevant for.
MARKER_LOOKBACK = 200


_PREP_PROMPT = (
    "[MEETING PREP - no one asked you anything. A meeting is starting shortly and you are "
    "Alex, writing the one page the founder should read on the way into it.]\n\n"
    "THE MEETING and WHAT WE KNOW below were gathered for you just now - real rows from the "
    "calendar, the pipeline, the talent pool and memory. Start from them. Use your read "
    "tools (search_memory, recall_conversations, find_deliverable, get_tasks, "
    "get_commitments, web_search) to fill in what they don't cover.\n\n"
    "What makes this worth reading is the part the invite does NOT say:\n"
    "- Who these people are TO US - where they came from, what stage they're at, what we "
    "last said to them and when.\n"
    "- What is OPEN with them - a follow-up we owe, a question they asked that we never "
    "answered, a deliverable we promised, a task with their name on it.\n"
    "- What this meeting has to ACHIEVE, and the one thing that would make it a wasted "
    "hour if it went unsaid.\n\n"
    "THE TEST BEFORE YOU WRITE ANYTHING: does this tell the founder something they could "
    "not get by reading the calendar invite? If we have never met these people, nothing is "
    "open with them, and memory has nothing - then you have nothing, and the correct output "
    "is NOTHING_TO_REPORT. A brief that restates the title, the time and the attendee list "
    "is noise with a nice header, and it is how a founder learns to ignore you. Silence "
    "costs nothing; a page of filler costs you the next one they would have read.\n\n"
    "NEVER INVENT A RELATIONSHIP. If the history is thin, say it is thin - 'first time we're "
    "talking to them, nothing on file' is a genuinely useful line. What you must never do is "
    "imply we have a history we do not, put words in their mouth from a previous meeting "
    "that is not in the data, or state a fact about their company you did not just look up. "
    "If you fill a gap to make advice concrete, it goes in *Assumed*, in plain words.\n\n"
    "Write SHORT - a founder reads this walking between rooms. These labelled parts, and "
    "nothing else:\n"
    "• *Who* - one line per person that matters: who they are to us and where we left it.\n"
    "• *Open with them* - what is outstanding on either side (omit if genuinely nothing).\n"
    "• *Go in with* - the 2-3 things to raise or land, in priority order, each concrete "
    "enough to say out loud.\n"
    "• *Assumed* - anything you filled in that the data didn't give you (omit if none).\n"
    "If there is genuinely nothing beyond what the invite already says, reply with exactly: "
    "NOTHING_TO_REPORT"
)


_FOLLOWUP_SYSTEM = (
    "Write this scheduled follow-up in English. Meeting titles, quoted messages and "
    "remembered chat preferences do not change its language. Preserve proper names. "
    "You are Alex, Chief of Staff. A meeting your founder had has just finished and you are "
    "sending the short nudge that turns it into follow-through.\n\n"
    "YOU WERE NOT IN THE ROOM. You have no notes, no transcript, no recording - you know "
    "only who the meeting was with and what was open going in. So you may ASK what came out "
    "of it. You may never SAY what came out of it. Do not summarise it, do not guess at "
    "decisions, do not write 'as discussed' or 'you agreed' about anything. Inventing an "
    "outcome for a meeting you did not attend is the single worst thing you could do here.\n\n"
    "Write 3-4 short lines, plain text, in your own voice:\n"
    "- Name the meeting and who it was with.\n"
    "- Ask the one question that captures the outcome - what was decided, or what they need "
    "from us next.\n"
    "- If something was open with them going in, remind them of it in one line and ask "
    "whether it moved.\n"
    "- Offer to log the follow-ups: they reply in a sentence and you turn it into tasks and "
    "commitments.\n\n"
    "No headers, no sign-off, no emoji, no bullet symbols beyond a simple dash. Warm, direct, "
    "brief - this is a nudge, not a report."
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value) -> datetime | None:
    """A timestamp from the calendar, as an aware UTC datetime, or None.

    Rows can carry a bare date (an all-day event) or a naive timestamp depending on how they
    were written; both are treated as UTC rather than dropped, because a meeting with a
    slightly wrong timezone still wants a brief and a crash here would silence the pass.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class MeetingPrepService:

    def __init__(self) -> None:
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.calendar_repository import CalendarRepository
        from app.repositories.memory_repository import MemoryRepository
        self._companies = CompanyRepository()
        self._items = CalendarRepository()
        self._memory = MemoryRepository()

    # ── Entry points (heartbeat) ──────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        """Both passes, every company. Called on every tick, not once a day."""
        totals = {"briefed": 0, "followed_up": 0, "companies": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"meeting prep: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid or not self._enabled(cid):
                continue
            totals["companies"] += 1
            try:
                totals["briefed"] += self.brief_upcoming(cid, company=c).get("briefed", 0)
            except Exception as e:
                log.warning(f"meeting prep failed for {cid}: {e}")
            try:
                totals["followed_up"] += self.follow_up_finished(cid, company=c).get("sent", 0)
            except Exception as e:
                log.warning(f"meeting follow-up failed for {cid}: {e}")
        return totals

    # ── Before: the prep brief ────────────────────────────────────────────────

    def brief_upcoming(self, company_id: str, *, company: dict | None = None,
                       force: bool = False) -> dict:
        company = company or self._companies.find_one(id=company_id)
        if not company:
            return {"briefed": 0, "reason": "no company"}

        now = _now()
        meetings = self._meetings_between(company_id, now, now + timedelta(minutes=LEAD_MINUTES))
        owner = self._owner_email(company)
        done = self._markers(company_id, PREP_MARKER)

        briefed = 0
        for row in meetings:
            if briefed >= MAX_BRIEFS_PER_TICK:
                break
            rid = str(row.get("id") or "")
            if not rid or (rid in done and not force):
                continue
            if not self._is_real_meeting(row, owner):
                continue
            # Marked BEFORE the run, not after. A crash or a timeout mid-brief would
            # otherwise leave the meeting unmarked, and the next tick - eight minutes
            # later - would send it again. A brief we failed to write is a brief the
            # founder never sees; a brief sent four times is one they mute.
            self._mark(company_id, PREP_MARKER, rid)
            if self._write_brief(company_id, company, row):
                briefed += 1
        return {"briefed": briefed, "candidates": len(meetings)}

    def _write_brief(self, company_id: str, company: dict, row: dict) -> bool:
        title = (row.get("title") or "Meeting").strip()
        digest, actions = self._review(
            company, _PREP_PROMPT + self._context(company_id, row, company))
        clean = (digest or "").strip()

        if not clean or "NOTHING_TO_REPORT" in clean.upper():
            log.info(f"meeting prep[{company_id[:8]}]: nothing worth sending for '{title[:40]}'")
            return False
        # Same two guards the proactive pass learned the hard way: a run that called no
        # tools looked at nothing, and a run that ran out of rounds ends mid-sentence in an
        # apology addressed to someone who never asked a question.
        if not actions:
            log.warning(f"meeting prep[{company_id[:8]}]: no tool calls, not delivering")
            return False
        if clean.lstrip().lower().startswith("that took more steps than expected"):
            log.warning(f"meeting prep[{company_id[:8]}]: ran out of iterations, not delivering")
            return False

        when = _parse(row.get("scheduled_at"))
        stamp = when.strftime("%H:%M UTC") if when else "shortly"
        from app.services.social.digest_delivery import deliver
        audience = self._audience(company, row)
        deliver(
            company_id, company, clean,
            header=f":memo: *Prep - {title} ({stamp})*\n\n",
            subject=f"Prep: {title} at {stamp}",
            kind="meeting_prep", subject_id=str(row.get("id") or "") or None,
            # The prep is the MORE sensitive of the two. A follow-up asks what came of a
            # meeting; a brief is everything we know about the person before it - their
            # history, open threads, what they last asked for - and posting that about a
            # client into a team channel is a worse breach than any summary.
            broadcast=audience["audience"] == TEAM,
        )
        # Kept as memory too, so the brief is still there when Alex is asked about this
        # person next month - the prep is often the only written record of a relationship.
        try:
            self._memory.save(company_id, "meeting_brief", title=f"Prep - {title}",
                              content=clean, source="meeting_prep")
        except Exception as e:
            log.debug(f"meeting brief memory save skipped: {e}")
        log.info(f"meeting prep[{company_id[:8]}]: briefed '{title[:40]}' ({len(actions)} tool calls)")
        return True

    # ── After: the follow-up nudge ────────────────────────────────────────────

    def follow_up_finished(self, company_id: str, *, company: dict | None = None,
                           force: bool = False) -> dict:
        company = company or self._companies.find_one(id=company_id)
        if not company:
            return {"sent": 0, "reason": "no company"}

        now = _now()
        # Wide enough to catch anything that ended inside the window once its assumed
        # duration is subtracted; each candidate is then checked exactly below.
        window_start = now - timedelta(minutes=FOLLOWUP_MAX_MINUTES + DEFAULT_MEETING_MINUTES)
        rows = self._meetings_between(company_id, window_start, now)
        owner = self._owner_email(company)
        briefed = self._markers(company_id, PREP_MARKER)
        done = self._markers(company_id, FOLLOWUP_MARKER)

        sent = 0
        for row in rows:
            if sent >= MAX_FOLLOWUPS_PER_TICK:
                break
            rid = str(row.get("id") or "")
            if not rid or (rid in done and not force):
                continue
            # Only meetings we thought were worth preparing for. If a meeting did not clear
            # the bar for a brief, chasing its outcome is exactly the busywork this is
            # supposed to replace.
            if rid not in briefed and not force:
                continue
            ended = self._ended_at(row)
            if not ended:
                continue
            age = (now - ended).total_seconds() / 60
            if not force and not (FOLLOWUP_MIN_MINUTES <= age <= FOLLOWUP_MAX_MINUTES):
                continue
            # They already wrote it down themselves. Asking "what came out of that?" about a
            # meeting the founder has visibly already actioned reads as not paying attention.
            if not force and self._already_captured(company_id, ended):
                log.info(f"meeting follow-up[{company_id[:8]}]: already actioned, staying quiet")
                self._mark(company_id, FOLLOWUP_MARKER, rid)
                continue

            self._mark(company_id, FOLLOWUP_MARKER, rid)
            if self._write_followup(company_id, company, row):
                sent += 1
        return {"sent": sent}

    def _write_followup(self, company_id: str, company: dict, row: dict) -> bool:
        title = (row.get("title") or "your meeting").strip()
        text = self._compose_followup(self._context(company_id, row, company))
        if not text:
            return False
        from app.services.social.digest_delivery import deliver
        audience = self._audience(company, row)
        sent = deliver(
            company_id, company, text,
            header=f":arrows_counterclockwise: *After - {title}*\n\n",
            subject=f"After: {title}",
            kind="meeting_followup", subject_id=str(row.get("id") or "") or None,
            # This digest asks something, so it needs somewhere to be answered.
            want_thread=True,
            # A meeting anybody outside the company was on never reaches Slack; the
            # founder still gets it everywhere else. Applied to the QUESTION and not only
            # to some future summary, because "what came out of your call with Acme?"
            # already names the client in a channel the whole team reads.
            broadcast=audience["audience"] == TEAM,
        )
        self._record_question(company_id, row, title, text, sent)
        log.info(f"meeting follow-up[{company_id[:8]}]: nudged on '{title[:40]}'"
                 + ("" if audience["audience"] == TEAM
                    else f" (off Slack - {audience['why']})"))
        return True

    def _record_question(self, company_id: str, row: dict, title: str,
                         text: str, sent: dict) -> None:
        """Remember having asked.

        Without this the nudge is fire-and-forget: a founder who read it on their phone and
        meant to reply later is never asked again, and Alex opens the next conversation as
        though he had never wondered. The Slack thread goes in too, so an answer typed
        straight into that thread can be matched back to the question it answers.
        """
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository
            OpenQuestionRepository().ask(
                company_id, text,
                subject_kind="meeting",
                subject_id=str(row.get("id") or "") or None,
                subject_label=title,
                # Every place it was asked. A reply in the Slack thread OR to the WhatsApp
                # message closes the same question - whichever the founder reaches first.
                refs=sent.get("refs") or {},
            )
        except Exception as e:
            log.debug(f"open question record skipped: {e}")

    def _compose_followup(self, context: str) -> str:
        """One short nudge. A plain LLM call, not an agent run - and that is a safety
        property, not a saving: with no tools there is nothing for the model to "research",
        so it cannot dress a guess about the meeting up as a finding."""
        try:
            from app.agents.ceo.agent import _llm_call, _use_primary_provider
            resp = _llm_call(
                _use_primary_provider(), grok_fast=True,
                messages=[
                    {"role": "system", "content": _FOLLOWUP_SYSTEM},
                    {"role": "user", "content": f"{context}\n\nWrite the nudge."},
                ],
                temperature=0.4, max_tokens=300,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"meeting follow-up compose failed: {e}")
            return ""

    def _already_captured(self, company_id: str, since: datetime) -> bool:
        """Did the founder log anything themselves after this meeting ended?"""
        try:
            from app.repositories.task_repository import TaskRepository
            for t in TaskRepository().get_by_company(company_id) or []:
                created = _parse(t.get("created_at"))
                if created and created >= since:
                    return True
        except Exception as e:
            log.debug(f"follow-up capture check skipped: {e}")
        return False

    # ── The agent run (same capability boundary as the proactive pass) ────────

    def _review(self, company: dict, prompt: str) -> tuple[str, list]:
        from app.agents.ceo.agent import CeoAgent
        from app.services.company.proactive_service import SAFE_TOOLS, brief_language
        agent = CeoAgent(company["id"])
        agent._response_contract = brief_language(company["id"])
        # Read / research / internal-record only - identical to the daily pass. An
        # unsupervised run must not be able to email an attendee about the meeting it is
        # preparing for, however sensible that looks from inside the prompt.
        agent._tools_override = SAFE_TOOLS
        # Fewer rounds than the daily review: the context is already gathered and the
        # question is narrow - who are these people, what's open - not "audit the company".
        agent._max_iterations_override = 4
        try:
            reply, actions = agent.run(company, history=[], user_message=prompt)
            return reply or "", actions or []
        except Exception as e:
            log.warning(f"meeting prep review failed: {e}")
            return "", []

    # ── Context, gathered in Python before the model runs ─────────────────────

    def _context(self, company_id: str, row: dict, company: dict) -> str:
        """The meeting and everyone in it, as fact.

        Gathered here rather than left to the model for the same reason the daily pass
        gathers its signals: a run that must NOTICE something cannot depend on the model
        choosing to go and look, and a lookup that costs no judgement should not cost a
        tool round that the thinking needs.
        """
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        when = _parse(row.get("scheduled_at"))
        owner = self._owner_email(company)
        attendees = self._external_attendees(meta, owner)

        lines = [
            "\n\n=== THE MEETING (real, from the connected calendar) ===",
            f"Title: {row.get('title') or '(no title)'}",
            f"Starts: {when.isoformat() if when else 'unknown'} "
            f"({self._relative(when)})",
        ]
        # How long there is changes the advice: three things to land is a plan in an hour
        # and a fantasy in fifteen minutes.
        ends = self._ended_at(row)
        if when and ends:
            mins = int((ends - when).total_seconds() / 60)
            known = bool(_parse(meta.get("ends_at")) or meta.get("duration_minutes"))
            lines.append(f"Runs: {mins} minutes"
                         + ("" if known else " (assumed - the calendar didn't say)"))
        if meta.get("location"):
            lines.append(f"Location: {meta['location']}")
        if row.get("external_hangout_link"):
            lines.append(f"Video: {row['external_hangout_link']}")
        if meta.get("organizer"):
            lines.append(f"Organiser: {meta['organizer']}")
        lines.append(f"Attendees: {', '.join(attendees) if attendees else '(none listed)'}")
        if row.get("body"):
            lines.append(f"Invite says: {str(row['body'])[:800]}")

        known = [self._who_is(company_id, e) for e in attendees]
        known = [k for k in known if k]
        lines.append("\n=== WHAT WE KNOW ABOUT THEM (real rows; absence means we have nothing) ===")
        lines.extend(known or ["- Nothing on file for anyone in this meeting."])

        open_items = self._open_with(company_id, attendees, row.get("title") or "")
        if open_items:
            lines.append("\n=== OPEN ON OUR SIDE (may or may not relate - judge) ===")
            lines.extend(open_items)
        return "\n".join(lines)

    def _who_is(self, company_id: str, email: str) -> str:
        """One line on a person, from wherever this company already has them."""
        facts: list[str] = []
        try:
            from app.repositories.lead_repository import LeadRepository
            lead = LeadRepository().find_by_email(company_id, email)
            if lead:
                facts.append(f"in the pipeline as {lead.get('name') or email}"
                             f"{', ' + lead['company'] if lead.get('company') else ''}"
                             f", stage {lead.get('stage') or 'unset'}"
                             f"{', status ' + lead['status'] if lead.get('status') else ''}")
        except Exception as e:
            log.debug(f"lead lookup skipped for {email}: {e}")
        try:
            from app.repositories.listing_repository import ListingRepository
            person = ListingRepository().find_by_email(company_id, email)
            if person:
                facts.append(f"in the talent pool as {person.get('title') or 'a candidate'}"
                             f", status {person.get('status') or 'unset'}")
        except Exception as e:
            log.debug(f"talent pool lookup skipped for {email}: {e}")
        try:
            hits = self._memory.search(company_id, email, limit=3)
            for h in hits:
                content = (h.get("content") or "").strip()
                if content:
                    facts.append(f"memory: {content[:200]}")
        except Exception as e:
            log.debug(f"memory lookup skipped for {email}: {e}")

        if not facts:
            return f"- {email}: nothing on file - we have not dealt with them before."
        return f"- {email}: " + "; ".join(facts)

    def _open_with(self, company_id: str, attendees: list[str], title: str) -> list[str]:
        """Follow-ups we owe that mention someone in the room or the meeting's subject.

        Matched on tokens taken from THIS meeting - the attendees' names and the words in
        its title - so there is no vocabulary to maintain and nothing to keep in sync. It
        over-matches on purpose: a commitment surfaced next to a meeting it turns out not to
        concern costs the founder one glance, while one that never surfaces costs the thing
        it was a commitment to do.
        """
        tokens = {t.lower() for t in title.split() if len(t) > 3}
        for e in attendees:
            local, _, domain = e.partition("@")
            tokens.update(p.lower() for p in local.replace(".", " ").split() if len(p) > 2)
            root = domain.split(".")[0].lower()
            if len(root) > 2:
                tokens.add(root)
        if not tokens:
            return []

        out: list[str] = []
        try:
            from app.repositories.commitment_repository import CommitmentRepository
            for c in CommitmentRepository().get_open(company_id, limit=25):
                desc = (c.get("description") or "").strip()
                if desc and any(t in desc.lower() for t in tokens):
                    due = str(c.get("due_date") or "")[:10]
                    out.append(f"- [we owe] {desc[:200]}" + (f" (due {due})" if due else ""))
        except Exception as e:
            log.debug(f"open commitments skipped: {e}")
        try:
            from app.repositories.task_repository import TaskRepository
            for t in TaskRepository().get_by_company(company_id) or []:
                if t.get("status") in ("done", "completed", "cancelled"):
                    continue
                name = (t.get("title") or "").strip()
                if name and any(tok in name.lower() for tok in tokens):
                    due = str(t.get("due_date") or "")[:10]
                    out.append(f"- [task, {t.get('status')}] {name[:200]}"
                               + (f" (due {due})" if due else ""))
        except Exception as e:
            log.debug(f"open tasks skipped: {e}")
        return out[:12]

    # ── Selecting meetings ────────────────────────────────────────────────────

    def _meetings_between(self, company_id: str, start: datetime, end: datetime) -> list[dict]:
        rows = self._items.list_range(
            company_id, start.isoformat(), end.isoformat(), content_type="event")
        return [r for r in rows if r.get("status") != "cancelled"]

    def _is_real_meeting(self, row: dict, owner_email: str) -> bool:
        """A meeting is with people, and it happens at a time.

        An all-day entry is a marker (someone's leave, a conference week) rather than
        something to walk into prepared, and an event whose only attendee is the founder is
        a block of focus time. Both belong to the daily pass's horizon scan, which already
        sees anything with a date on it.
        """
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        if meta.get("all_day"):
            return False
        if not _parse(row.get("scheduled_at")):
            return False
        return bool(self._external_attendees(meta, owner_email))

    @staticmethod
    def _external_attendees(meta: dict, owner_email: str) -> list[str]:
        owner = (owner_email or "").strip().lower()
        seen: list[str] = []
        for a in (meta.get("attendees") or []):
            email = str(a or "").strip().lower()
            if email and email != owner and email not in seen:
                seen.append(email)
        return seen[:MAX_ATTENDEES]

    def _ended_at(self, row: dict) -> datetime | None:
        """When the meeting finished - known if we can, assumed only if we must.

        Three sources, best first. The provider's own end time is the real answer and the
        one that should almost always win; a duration is what our own rows carry; the
        constant is a guess, and a guess is how a nudge about a three-hour workshop lands
        while the founder is still sitting in it.
        """
        start = _parse(row.get("scheduled_at"))
        if not start:
            return None
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}

        ends = _parse(meta.get("ends_at"))
        # An end before its own start is corrupt rather than informative - fall through
        # rather than report a meeting that finished before it began.
        if ends and ends > start:
            return ends

        try:
            minutes = int(meta.get("duration_minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        return start + timedelta(minutes=minutes or DEFAULT_MEETING_MINUTES)

    @staticmethod
    def _relative(when: datetime | None) -> str:
        if not when:
            return "time unclear"
        mins = int((when - _now()).total_seconds() / 60)
        if mins < -60:
            return f"ended around {abs(mins) // 60}h ago"
        if mins < 0:
            return f"started {abs(mins)}m ago"
        return "starting now" if mins < 5 else f"in {mins}m"

    def _audience(self, company: dict, row: dict) -> dict:
        """Who may hear about this meeting, from who was on the invite.

        Read fresh at each delivery rather than stored on the row: an attendee added the
        morning of the meeting changes the answer, and a decision cached the day before
        would post it anyway.
        """
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        return classify(company, meta.get("attendees") or [],
                        self._owner_email(company))

    def _owner_email(self, company: dict) -> str:
        from app.services.social.digest_delivery import owner_email
        return owner_email(company.get("owner_id") or "").lower()

    # ── Guards / dedupe ───────────────────────────────────────────────────────

    def _enabled(self, company_id: str) -> bool:
        """The same monitoring opt-out the rest of the heartbeat honours."""
        try:
            from app.services.company.guardrail_service import GuardrailService
            return bool(GuardrailService().get_guardrails(company_id)
                        .get("monitoring_enabled", True))
        except Exception:
            return True

    def _markers(self, company_id: str, marker_type: str) -> set[str]:
        try:
            rows = self._memory.get_by_type(company_id, marker_type, limit=MARKER_LOOKBACK)
            return {(r.get("content") or "").strip() for r in rows}
        except Exception as e:
            log.debug(f"marker read skipped ({marker_type}): {e}")
            return set()

    def _mark(self, company_id: str, marker_type: str, item_id: str) -> None:
        try:
            self._memory.save(company_id, marker_type, title=None, content=item_id,
                              source="meeting_prep")
        except Exception as e:
            log.debug(f"marker write skipped ({marker_type}): {e}")
