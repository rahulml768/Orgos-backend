"""The one tier that costs money, and the only one that gets to read the words.

Everything above it is evidence: a sender said it sends bulk, Gmail sorted it away, this
workspace already settled that address. Everything left over is a message nobody has a fact
about, and that is what a model is for.

MEASURED, so the shape of the job is known rather than assumed. On a real business mailbox,
121 messages over 8 days: 34 settled structurally, 81 by two learned senders, and SIX
reached here. Six a week. That changes what this should be optimised for - not throughput,
not cost, but being right, because it is the last thing standing between a message and a
founder never seeing it.

THE QUESTION IS NOT "IS THIS IMPORTANT". Important is subjective, varies per founder, and a
model asked it will confidently invent a hierarchy of somebody else's business. The question
that generalises is narrower and answerable from the message itself:

    Does this need the founder to DO or DECIDE something?
    Or is it a record of something that already happened?

"Task updated: test" is a record. "Re: Web Dev - the client is asking about scope" is
somebody waiting. A calendar invite is a decision. A deploy alert about your own backend is
an action. A terms-of-use update is a record. That line holds across businesses because it
is about the message, not about the reader's priorities.

AND `hold` DOES NOT MEAN UNIMPORTANT. It means nothing is being asked of you right now. The
distinction matters because a model told to sort by importance will hold things that are
merely calm - a signed contract landing, a payment confirmation - and those are exactly what
a founder wants to see even though there is nothing to do about them.

NOTHING HERE MAY DROP. The verdicts are surface and hold, and both stay visible. A model
does not get to make something unfindable on the strength of one reading of one email.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: Messages per model call. Batched because they are cheap to read together and each one
#: alone is a round trip; small enough that one bad message cannot cost a whole mailbox.
BATCH = 8

#: How many rows one pass judges. Six a week reach here on a real mailbox, so this is
#: generous - it exists to bound a backlog, not to ration a queue.
SWEEP_LIMIT = 40

#: How many messages from one sender must agree before a rule is proposed.
#:
#: One message is not a pattern. Two is a coincidence. Three from the same address, judged
#: the same way, is the point at which asking again is paying for an answer already given -
#: and it is still low enough that a sender's behaviour has not had time to change.
RULE_EVIDENCE = 3

_SYSTEM = (
    "You sort a business owner's mailbox. For each message, decide ONE thing:\n\n"
    "  surface  - it needs them to do or decide something, or somebody is waiting on them\n"
    "  hold     - it is a record of something that already happened\n\n"
    "That is the whole question. Do NOT rank by importance - you do not know this "
    "business, and a hierarchy you invent for it will be wrong in ways nobody can see.\n\n"

    "HOLD IS NOT 'UNIMPORTANT'. It means nothing is being asked of them right now. A "
    "signed contract landing, a payment that went through, a task somebody closed - these "
    "can be excellent news and still be records. They are held, not hidden, and the owner "
    "can read every one of them.\n\n"

    "SURFACE WHEN A PERSON WROTE IT AND IS WAITING. A human sentence addressed to them - a "
    "question, a request, a complaint, a reply in a thread they are part of - is surfaced "
    "even when it arrives through a tool. A comment inside a project tool is still somebody "
    "talking to them; the notification wrapper does not change that.\n\n"

    "SURFACE WHEN SOMETHING IS BREAKING OR EXPIRING. A service that is down or over its "
    "limits, a payment that failed, a certificate or card about to expire, a security "
    "alert, a deadline that lands on them. These are usually machine-sent, and being "
    "machine-sent has nothing to do with whether it matters.\n\n"

    "HOLD ROUTINE TOOL TRAFFIC. Status changes, items created or moved, someone was "
    "assigned something, a digest of activity, a receipt for something expected, terms "
    "updates. Nothing is being asked of them.\n\n"

    "AND THE LINE BETWEEN THOSE TWO IS WHERE THE WORK IS - it is not 'does this ask for "
    "anything', it is 'does it ask for anything HERE, in the mail'.\n\n"

    "A tool reporting what it did is a record even when what it did involves them: a task "
    "created, assigned, updated, moved, marked overdue, a milestone changed. That work "
    "lives in the tool, where they already work, and the email is a copy of an event. It "
    "is held no matter how urgent the item itself sounds - 'assigned to you' is the tool "
    "describing its own state, not a person waiting on a reply.\n\n"

    "What breaks that is A PERSON'S OWN WORDS. If somebody wrote a sentence to them - a "
    "question, an answer, a complaint, a nudge - it is surfaced, wherever it arrived from. "
    "The same project tool sends both, one after the other, and telling them apart IS the "
    "job: 'Task updated: login screen' is a record; 'Re: login screen - which flow do you "
    "want?' is a person waiting.\n\n"

    "WHEN YOU CANNOT TELL, SURFACE IT. The two mistakes are not equal: a wrongly surfaced "
    "message costs a few seconds of attention, and a wrongly held one costs a customer, a "
    "deadline, or an outage nobody looked at. Uncertainty is a reason to show, never to "
    "quieten.\n\n"

    "For each message return:\n"
    "  id       - exactly as given\n"
    "  verdict  - 'surface' or 'hold'\n"
    "  reason   - one short clause, in plain words, that the owner could disagree with. "
    "'a client is asking about scope' is a reason; 'low priority' is a label.\n\n"
    'Return ONLY JSON: {"verdicts": [{"id": str, "verdict": str, "reason": str}]}'
)


class InboxJudge:
    """Reads what nothing else could settle, and never hides anything."""

    def sweep(self, limit: int = SWEEP_LIMIT) -> dict:
        try:
            rows = (supabase.table("inbound_emails").select("*")
                    .eq("source", "inbox").eq("attention", "review")
                    .order("received_at", desc=True)
                    .limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"inbox judge sweep: could not list: {e}")
            return {"surfaced": 0, "held": 0, "failed": 0}

        counts = {"surfaced": 0, "held": 0, "failed": 0, "rules": 0}
        by_company: dict[str, list[dict]] = {}
        for row in rows:
            by_company.setdefault(row.get("company_id"), []).append(row)

        for company_id, group in by_company.items():
            judged: list[tuple[dict, dict]] = []
            for i in range(0, len(group), BATCH):
                batch = group[i:i + BATCH]
                verdicts = self._judge(batch)
                if verdicts is None:
                    # Left as `review`, so the next pass tries again. A message the model
                    # could not be asked about is not a message that needs nothing.
                    counts["failed"] += len(batch)
                    continue
                for row in batch:
                    v = verdicts.get(str(row.get("id")))
                    if not v:
                        counts["failed"] += 1
                        continue
                    out = self._verdict(v)
                    self._save(row.get("id"), out)
                    counts["surfaced" if out["attention"] == "surface" else "held"] += 1
                    judged.append((row, out))
            counts["rules"] += self._propose_rules(company_id, judged)

        if any(counts.values()):
            log.info(f"inbox judge: {counts}")
        return counts

    # ── The model call ─────────────────────────────────────────────────────────

    def _judge(self, batch: list[dict]) -> dict[str, dict] | None:
        from app.agents.ceo_agent import _default_use_gemini, _llm_call
        from app.services.content_critic import _loads

        try:
            resp = _llm_call(
                _default_use_gemini(), grok_fast=True,
                messages=[{"role": "system", "content": _SYSTEM},
                          {"role": "user", "content": self._as_prompt(batch)}],
                temperature=0, max_tokens=900, reasoning_effort="low",
            )
            raw = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"inbox judge: model call failed: {e}")
            return None

        parsed = _loads(raw)
        if not isinstance(parsed, dict):
            return None
        out: dict[str, dict] = {}
        for v in parsed.get("verdicts") or []:
            if isinstance(v, dict) and v.get("id"):
                out[str(v["id"])] = v
        return out or None

    @staticmethod
    def _as_prompt(batch: list[dict]) -> str:
        parts = []
        for row in batch:
            raw = row.get("raw") or {}
            body = str(raw.get("TextBody") or raw.get("preview") or "").strip()
            parts.append(
                f"---\nid: {row.get('id')}\n"
                f"from: {row.get('original_from') or 'unknown'}\n"
                f"to: {row.get('original_to') or ''}\n"
                f"subject: {row.get('subject') or '(none)'}\n"
                f"{body[:1200]}"
            )
        return "\n".join(parts)

    # ── Turning repetition into a rule ─────────────────────────────────────────

    def _propose_rules(self, company_id: str, judged: list[tuple[dict, dict]]) -> int:
        """A sender judged the same way enough times is a decision worth keeping.

        Proposed by the model, and capped at what a model is allowed to decide: the rule
        can hold or surface and can never drop, and the founder sees everything held and
        can overrule any of it. Without this the same two addresses are re-judged every
        week forever - on the mailbox this was measured against, that is 81 of 87 messages
        paying for an answer already given.
        """
        agree: dict[str, list[str]] = {}
        for row, out in judged:
            sender = str(row.get("original_from") or "").strip().lower()
            if sender:
                agree.setdefault(sender, []).append(out["attention"])

        from app.repositories.inbox_rule_repository import InboxRuleRepository

        repo = InboxRuleRepository()
        existing = repo.active_rules(company_id)
        made = 0
        for sender, verdicts in agree.items():
            if sender in existing or len(verdicts) < RULE_EVIDENCE:
                continue
            if len(set(verdicts)) != 1:
                # The same sender sending both kinds - a project tool that carries both
                # status noise and a client's actual words. That sender does not get a
                # rule, because the rule would be wrong half the time and wrong in the
                # direction that hides somebody talking.
                log.info(f"inbox judge: {sender} sends both kinds - no rule")
                continue
            if repo.teach(company_id, sender, verdicts[0],
                          reason=f"every one of the last {len(verdicts)} was the same kind",
                          evidence_count=len(verdicts), created_by="model"):
                made += 1
        return made

    # ── Writing back ───────────────────────────────────────────────────────────

    @staticmethod
    def _verdict(v: dict) -> dict:
        verdict = str(v.get("verdict") or "").strip().lower()
        # Anything unrecognised surfaces. The model returning something unexpected is not a
        # reason to quieten a message - and `drop` is not reachable from here at all.
        if verdict not in ("surface", "hold"):
            verdict = "surface"
        return {
            "attention": verdict,
            "attention_reason": str(v.get("reason") or "").strip()[:300] or "judged",
            "attention_by": "model",
            "attention_at": datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def _save(email_id, fields: dict) -> None:
        try:
            supabase.table("inbound_emails").update(fields).eq("id", email_id).execute()
        except Exception as e:
            log.warning(f"inbox judge: could not save for {email_id}: {e}")
