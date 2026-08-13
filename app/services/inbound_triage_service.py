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

#: Which door's mail this pipeline runs on, for now.
#:
#: Mail read straight from a mailbox lands in the same table (see migration 098) and is
#: deliberately left alone: every prompt from here on is written for a message a human
#: chose to forward, and an inbox is the opposite population - mostly machine-sent, mostly
#: needing nothing. Pointed at one unchanged, this would spend a model call on every
#: newsletter and put drafted replies to some of them in front of the founder.
#:
#: Named once and imported by each sweep rather than typed into five queries, because the
#: day this widens it has to widen everywhere at once. A pipeline half-pointed at the inbox
#: is worse than either state.
PIPELINE_SOURCE = "forward"

#: How many untriaged emails one sweep will work through. A backlog is worked oldest
#: first; the cap is here so a bad night cannot turn the heartbeat into a long job that
#: blocks everything else on the same tick.
SWEEP_LIMIT = 25

_SYSTEM = (
    "You read one email that a business owner has FORWARDED to their assistant, and you "
    "decide what it is. You are not filtering an inbox - the owner already did that by "
    "choosing to forward this. That choice is your starting point.\n\n"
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
    "guessed reads as certain. Empty if no time is mentioned.\n\n"
    'Return ONLY JSON: {"kind": str, "asks_for": str, "deadline": str}'
)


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
            rows = (supabase.table("inbound_emails").select("*")
                    .is_("kind", "null").eq("source", PIPELINE_SOURCE)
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
        from app.agents.ceo_agent import _default_use_gemini, _llm_call
        from app.services.content_critic import _loads

        try:
            resp = _llm_call(
                _default_use_gemini(), grok_fast=True,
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
        """What the model sees. The founder's own note is not separated out here because
        it cannot be reliably found yet - reading the forwarded structure is step 3. Until
        then the whole body goes in, and the instruction tells the model that a note at the
        top is the owner speaking."""
        raw = row.get("raw") or {}
        body = (raw.get("TextBody") or raw.get("StrippedTextReply")
                or raw.get("HtmlBody") or "")
        return (
            f"FORWARDED BY: {row.get('forwarded_by') or 'the owner'}\n"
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
