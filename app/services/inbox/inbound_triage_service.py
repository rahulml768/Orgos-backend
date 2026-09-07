"""One cheap read of a forwarded email, so the expensive ones are earned.

A founder forwards a customer's email. Most of those need a reply - but some are bounces,
out-of-office replies and delivery notices, and putting those through a full
understand-and-draft pass costs real money to produce nothing.

So this runs first, once, and writes what it found into columns. Everything after reads
those columns instead of re-reading the body: two steps that each parse the same prose
will eventually disagree about it, and the founder is the one who finds out.

TWO THINGS THIS GETS RIGHT ON PURPOSE.

`noise` is rare here, and that is the opposite of an inbox filter. A filter starts from
"most of this is junk". This starts from "a person read it and chose to forward it" - the
forward is itself the signal, and the founder has already done the filtering. So noise
means the message is mechanically not a message. It never means "a human wrote this and I
judge it unimportant". Get that backwards and Alex silently drops the things the founder
deliberately handed her, and nothing anywhere says so.

A FAILURE IS NEVER A VERDICT. If the model call fails, `kind` stays null and the reason is
recorded. It must not become 'noise', because a customer's email lost to a timeout looks
exactly like a customer's email correctly ignored, and only one of those is survivable.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

KINDS = ("request", "fyi", "noise")

#: WHICH MAIL THIS PIPELINE MAY ACT ON. Applied to every sweep's query, and the only place
#: that answer is written down.
#:
#: Until now this was `source = 'forward'` and nothing else, because a forward is a human
#: choosing to hand one message over, and a mailbox is the opposite population - mostly
#: machine-sent, mostly needing nothing. Pointed at a raw inbox, these sweeps would spend a
#: model call on every newsletter and put drafted replies to some of them in front of a
#: founder.
#:
#: What changed is not the caution, it is that the choosing now happens earlier. The filter
#: and the judge sort a mailbox into drop / hold / surface, and `surface` means a specific
#: claim was made and recorded: something in this message is being asked OF THE READER.
#: Measured on the connected mailbox, that is 11 messages out of 444. So the admission rule
#: is not "forwards, plus the inbox" - it is "forwards, plus the handful of inbox messages
#: that already passed a judgement", and a message that was merely READ still reaches
#: nothing here.
#:
#: WHY 'surface' AND NOT 'not dropped'. `hold` looks close enough to include and is exactly
#: what must not be: holding is defended by the promise that nothing acts on held mail, and
#: a draft raised from it would break that promise in the one visible way - an approval, in
#: front of the founder, for a message the system decided not to show them.
#:
#: A FUNCTION RATHER THAN A CONSTANT, because the rule stopped being one value. Written once
#: and applied by each sweep, because the day it changes again it has to change everywhere at
#: once: a pipeline half-pointed at the inbox is worse than either state.
_ADMISSIBLE = "source.eq.forward,and(source.eq.inbox,attention.eq.surface)"


def admissible(query):
    """Narrow a sweep's query to the mail this pipeline is allowed to act on.

    Every sweep selects on "not done yet", and a mailbox is an endless supply of
    not-done-yet. This is what stands between that and a model call per newsletter.
    """
    return query.or_(_ADMISSIBLE)

#: How many untriaged emails one sweep will work through. A backlog is worked oldest
#: first; the cap is here so a bad night cannot turn the heartbeat into a long job that
#: blocks everything else on the same tick.
SWEEP_LIMIT = 25

_SYSTEM = (
    "You read one email that reached a business owner's assistant, and you decide what it "
    "is. You are not filtering an inbox: something already decided this message was worth "
    "looking at, and that decision is your starting point. Each message says which it was - "
    "the owner forwarded it themselves, or an earlier pass read it in their mailbox and "
    "judged that something in it is being asked of them. Either way the sorting is done and "
    "you are not being asked to redo it.\n\n"
    "Return one of three kinds:\n"
    "  request - somebody wants something. A reply, a price, a document, a meeting, a "
    "decision. If there is any question or ask in it, it is a request.\n"
    "  fyi     - a real person is telling them something they should know, but nothing is "
    "being asked of them.\n"
    "  noise   - the message is not a message: an automatic out-of-office, a bounce or "
    "delivery failure, a subscription confirmation, a newsletter that was forwarded by "
    "mistake.\n\n"
    "NOISE IS NOT A JUDGEMENT ABOUT IMPORTANCE. If a human wrote it deliberately to a "
    "human, it is a request or an fyi, however small it seems. Calling it noise makes it "
    "disappear, and the owner is not told - so when it is genuinely borderline, choose "
    "fyi.\n\n"
    "THE OWNER'S OWN NOTE, if there is one at the top of the forward, is the clearest "
    "statement of what they want. Read it as an instruction, not as part of the email.\n\n"
    "Also return:\n"
    "  asks_for - what the sender wants, one line, in their terms. Empty if nothing is "
    "asked.\n"
    "  deadline - the PHRASE used, copied ('by Friday', 'end of the month'). Do NOT turn "
    "it into a date - you do not know today's date or their timezone, and a date you "
    "guessed reads as certain. Empty if no time is mentioned.\n"
    "  answer_by - 'reply' or 'elsewhere'. A SEPARATE QUESTION FROM kind, and the one that "
    "decides whether anything gets written. Not 'is something being asked' - you already "
    "answered that - but 'is a sentence written back the thing being asked for'.\n"
    "    reply     - a person wrote, and will read what is written back to them.\n"
    "    elsewhere - the ask is real and an email cannot satisfy it. An alert about the "
    "owner's own systems wants them to go and look, and the address it came from is a "
    "robot. An invitation wants an RSVP: a sentence saying yes leaves the invite showing "
    "no response, so the organiser still does not know. A tool asking for an action wants "
    "the action, in the tool.\n"
    "  Judge it by asking who reads the reply and whether it settles anything. 'elsewhere' "
    "is not a smaller kind of request - the owner is still told, in their own words, that "
    "this wants them. It only means nobody should write an email about it, because an "
    "email that looks like an answer while the real ask sits untouched is worse than no "
    "email: the owner believes it is handled.\n\n"
    'Return ONLY JSON: {"kind": str, "asks_for": str, "deadline": str, "answer_by": str}'
)


#: What `answer_by` may say. Only 'reply' opens the drafting queue.
ANSWERS = ("reply", "elsewhere")


def _answer_by(verdict: dict, kind: str) -> str | None:
    """Whether writing back is the response being asked for.

    UNRECOGNISED AND MISSING BOTH BECOME 'elsewhere', which is the opposite of how `kind`
    handles the same problem - and deliberately so. A bad `kind` leaves the row untriaged so
    a human eventually sees it, because the cost there is a delay. Here the cost of guessing
    wrong is an email written to a robot, or a reply that reads as an answer while the real
    ask sits untouched. So a model that returns something this code does not understand buys
    a message that stays in the digest and produces no draft, which is exactly what an
    unclear message deserves.

    Only requests can be answered at all, so fyi and noise settle here without asking.
    """
    if kind != "request":
        return "elsewhere"
    value = str(verdict.get("answer_by") or "").strip().lower()
    return value if value in ANSWERS else "elsewhere"


class InboundTriageService:

    def triage(self, row: dict) -> dict:
        """Classify one stored email and write the verdict onto its row.

        Returns what was written, or `{"failed": ...}` - and on failure the row keeps a
        null `kind`, so the next sweep picks it up again.
        """
        email_id = row.get("id")
        verdict = self._judge(row)
        if verdict is None:
            self._record_failure(email_id, "triage model returned nothing usable")
            return {"failed": "no verdict"}

        kind = str(verdict.get("kind") or "").strip().lower()
        if kind not in KINDS:
            # An unrecognised label is not a reason to invent one. Left untriaged and
            # visible - guessing 'noise' here would be the exact failure this class of
            # bug is made of.
            self._record_failure(email_id, f"model returned an unknown kind: {kind!r}")
            return {"failed": f"unknown kind {kind!r}"}

        fields = {
            "kind": kind,
            "asks_for": (str(verdict.get("asks_for") or "").strip() or None),
            "deadline": (str(verdict.get("deadline") or "").strip() or None),
            "answer_by": _answer_by(verdict, kind),
            "status": "triaged",
            "triaged_at": datetime.now(timezone.utc).isoformat(),
            "triage_error": None,
        }
        try:
            supabase.table("inbound_emails").update(fields).eq("id", email_id).execute()
        except Exception as e:
            log.warning(f"inbound triage: could not save verdict for {email_id}: {e}")
            return {"failed": str(e)[:120]}

        log.info(f"inbound triage: {kind} - {(fields['asks_for'] or 'nothing asked')[:70]!r}")
        return fields

    def triage_one(self, email_id: str) -> dict:
        """Fetch and triage a single email. Used right after it arrives, so the founder is
        not waiting on the next heartbeat for anything to happen."""
        try:
            rows = (supabase.table("inbound_emails").select("*")
                    .eq("id", email_id).limit(1).execute().data or [])
        except Exception as e:
            log.warning(f"inbound triage: could not read {email_id}: {e}")
            return {"failed": "read failed"}
        if not rows:
            return {"failed": "no such email"}
        if rows[0].get("kind"):
            # Already decided. Postmark retries, and the immediate trigger and the sweep
            # can both reach the same row - none of that should pay for a second call.
            return {"skipped": "already triaged"}
        return self.triage(rows[0])

    def sweep(self) -> dict:
        """The backstop. Anything the immediate pass missed - a restart mid-task, a model
        blip, an email stored while the key was wrong - is picked up here."""
        try:
            rows = (admissible(supabase.table("inbound_emails").select("*")
                               .is_("kind", "null"))
                    .order("received_at")
                    .limit(SWEEP_LIMIT).execute().data or [])
        except Exception as e:
            log.warning(f"inbound triage sweep: could not list untriaged: {e}")
            return {"triaged": 0, "failed": 0}

        done = failed = 0
        for row in rows:
            try:
                out = self.triage(row)
            except Exception as e:
                log.warning(f"inbound triage sweep: {row.get('id')} raised: {e}")
                failed += 1
                continue
            if out.get("failed"):
                failed += 1
            else:
                done += 1
        if done or failed:
            log.info(f"inbound triage sweep: {done} triaged, {failed} still waiting")
        return {"triaged": done, "failed": failed}

    # ── The one model call ─────────────────────────────────────────────────────

    def _judge(self, row: dict) -> dict | None:
        from app.agents.ceo.agent import _use_primary_provider, _llm_call
        from app.services.content.content_critic import _loads

        try:
            resp = _llm_call(
                _use_primary_provider(), grok_fast=True,
                messages=[{"role": "system", "content": _SYSTEM},
                          {"role": "user", "content": self._as_prompt(row)}],
                temperature=0, max_tokens=500,
                # gpt-oss thinks inside the same budget it answers from, and this is a
                # small classification - see _llm_call, where an unset effort on a 500
                # token budget is how the router came back empty.
                reasoning_effort="low",
            )
            raw = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"inbound triage: model call failed: {e}")
            return None
        return _loads(raw)

    @staticmethod
    def _as_prompt(row: dict) -> str:
        """What the model sees.

        HOW IT ARRIVED LEADS, because the two doors mean different things and the prompt
        leans on the difference. A forward carries the owner's own choice, and often their
        note at the top - which is them speaking to the assistant, not part of the email.
        Mail read from the mailbox carries no note and no owner's words at all; what it
        carries instead is a judgement already made about it, and telling the model the
        message was 'forwarded by' its own recipient would be a plain untruth that invites
        it to hunt for an instruction nobody wrote.
        """
        raw = row.get("raw") or {}
        # Words, not markup - see app/core/email_text. Most mail carries no plain-text
        # part, and deciding what a message IS from its doctype is how a project tool's
        # notification was read as somebody asking for something.
        from app.core.email_text import body_of
        body = body_of(raw)
        if (row.get("source") or "forward") == "inbox":
            arrival = (
                f"READ FROM THE MAILBOX OF: {row.get('forwarded_by') or 'the owner'}\n"
                f"FROM: {row.get('original_from') or 'unknown'}\n"
                "ALREADY ESTABLISHED: an earlier pass judged that something here is being "
                "asked of the owner"
                + (f" - {row['attention_reason']}" if row.get("attention_reason") else "")
                + ".\nThere is no note from the owner on this one; nobody wrote to you."
            )
        else:
            arrival = f"FORWARDED BY: {row.get('forwarded_by') or 'the owner'}"
        return (
            f"{arrival}\n"
            f"SUBJECT: {row.get('subject') or '(none)'}\n\n"
            f"{str(body)[:6000]}"
        )

    @staticmethod
    def _record_failure(email_id, why: str) -> None:
        """Say what went wrong, and leave `kind` null so the sweep tries again."""
        log.warning(f"inbound triage failed for {email_id}: {why}")
        try:
            supabase.table("inbound_emails").update({
                "triage_error": why[:300],
            }).eq("id", email_id).execute()
        except Exception as e:
            log.warning(f"inbound triage: could not record failure: {e}")
