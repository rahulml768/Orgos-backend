"""Writing the reply, and stopping.

The last step, and the only one a customer ever sees. Everything before this was Alex
understanding a forwarded email; this is Alex answering it - or rather, proposing an answer
and handing it to a person.

THE DRAFT NEVER SENDS. Nothing in this file can put an email on the wire, and that is
structural rather than a rule someone is trusted to remember: the send lives in the approval
executor, and the only way to reach it is for a human to approve. Writing is reversible - a
bad draft is deleted and nobody knows. Sending is not. One wrong reply from the founder's
own address to their own customer costs more than every correct one earns.

WHAT IT IS ALLOWED TO KNOW. The company's recorded facts (`companies.knowledge` - what
their own site actually states) and the customer's email. Nothing else, and specifically
nothing invented. A model asked to answer a customer will always produce an answer, and a
plausible price on a page that never stated one is the failure mode that survives review:
it reads exactly like a correct reply. So the draft answers what the facts cover, and says
plainly what it could not - and `draft_unknowns` carries that to the founder before they
approve rather than after a customer has been told something untrue.

WHAT IT REFUSES TO DRAFT, and why each is a refusal rather than a best effort:

    kind != 'request'       nobody is waiting on an answer to a bounce or an fyi
    identity_status != 'resolved'   we do not know which address it may come from, and a
                            reply from the wrong one breaks the customer's thread. 'ask' is
                            a hold - the founder has been asked, and this waits.
    draft_status set        already drafted. The webhook's immediate pass and the sweep can
                            both reach the same row, and two drafts of one customer email is
                            the founder being asked the same question twice.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: The approval type. The executor that actually sends is keyed on this string - see
#: ApprovalService._execute_inbound_reply.
APPROVAL_TYPE = "inbound_reply"

#: How many undrafted emails one sweep works through. Each is a model call, so this is
#: lower than triage's: a backlog is worth clearing steadily, not in one long tick.
SWEEP_LIMIT = 10


def recipient(row: dict) -> str:
    """The address this reply is actually sent to.

    NOT always whoever sent the message, which is what this used to assume. A project tool
    sends every notification from one shared address and puts a per-person routing address
    in Reply-To; answering the From address there reaches a notification mailbox that goes
    nowhere, while the person who asked keeps waiting. Measured on the connected mailbox,
    15 of the surfaced messages were exactly that.

    `reply_to` is only ever set when it DIFFERS from the sender (see the mailbox sync), so
    this is not a preference between two spellings of one address - it is the sender's own
    declaration, taken over an assumption, and falling back to the sender when they made
    none. Which is also why the fallback is safe: null here means nothing was declared, not
    that we failed to look.
    """
    return ((row.get("reply_to") or "").strip()
            or (row.get("original_from") or "").strip())

_SYSTEM = (
    "You write the reply a business owner sends to their own customer. It goes out from "
    "their address, in their name. Write as THEM, in the first person - 'I', not 'we have '"
    "noted'. One person who runs a business, writing to one person who wrote to them.\n\n"

    "THE FIRST SENTENCE MUST CARRY SOMETHING THEY DO NOT ALREADY HAVE. They know they "
    "wrote to you; they know what they asked. A reply that opens by telling them what they "
    "sent has spent their attention on nothing, and every one of them reads as a form "
    "letter no matter how politely it is phrased. Open with the answer, or - if you have "
    "no answer - with the specific thing you are going to get them.\n\n"

    "ANSWER FROM THE FACTS BELOW, and answer properly. They are extracted from this "
    "company's own site, and a line may name a topic as not stated and then give the real "
    "answer anyway ('Pricing: NOT STATED, everything is free while in early access') - "
    "read the whole line. If the answer is there, give it in the reply. Sending a customer "
    "back to the owner for something written on their own website is worse than useless: "
    "it makes the owner do the work AND makes the customer wait.\n\n"

    "THREE THINGS YOU MAY NEVER DO.\n\n"

    "1. Do not invent. If the facts do not answer it - a price, a date, a certification, "
    "support hours, whether you do X - you do not answer it. No estimates, no 'typically', "
    "no ranges. An invented answer reads exactly like a real one and the customer acts on "
    "it.\n\n"

    "2. Do not agree to anything. This is the one that slips past, because agreeing reads "
    "like good manners rather than like a claim. If they ask for something by a date, you "
    "do not say it will be ready. Whether you can do the work, hold the price, take the "
    "meeting, ship to their country - you do not say yes and you do not say no. Only the "
    "owner can commit their business, and a promise you made for them is one they learn "
    "about when the customer holds them to it.\n"
    "   GIVING PERMISSION IS AGREEING. 'Go ahead', 'that's fine', 'you can do that without "
    "any issue' is a decision about the owner's own work, made by you, and it is acted on "
    "immediately by someone who believes they were cleared. Saying yes to a meeting or an "
    "invitation is the same act: the owner may have a reason not to be there.\n\n"

    "3. YOU HAVE NOT LOOKED AT ANYTHING. Everything you know is in the facts above and in "
    "the message itself. You have not opened their website, their project board, their "
    "documents, their inbox or their screen - so you cannot report the state of any of it: "
    "what a page currently shows, whether something is broken or already fixed, what a file "
    "or a row contains, how far along a piece of work is, what someone else did.\n"
    "   THIS IS THE HARDEST ONE TO CATCH, because a sentence describing the state of "
    "something does not read like a claim - it reads like a colleague who checked. It is "
    "invented all the same, and it is worse than an invented price: the person asking is "
    "the one who CAN see it, so they will either act on an answer that is wrong or realise "
    "the owner is guessing about their own work.\n"
    "   Rule of thumb: if answering would have required looking, you cannot answer. Say "
    "plainly that you are checking, name the specific thing, and put it in `unknowns`. That "
    "is a true sentence and a useful one - a description of something you never saw is "
    "neither.\n"
    "   AND AN OBSERVATION IN THE THREAD BELONGS TO WHOEVER MADE IT. This is how the rule "
    "above gets broken without anything being invented: the message itself often contains "
    "someone describing what they can see, and repeating it back as YOUR observation turns "
    "their sentence into a second, independent confirmation that does not exist. It is the "
    "worst possible answer to the commonest question in a thread - 'this is what I see, do "
    "you see something different?' - because agreement from a second pair of eyes is "
    "exactly what they asked for and exactly what you cannot give. Read whose words they "
    "are before you use them: theirs are context, not something you checked.\n\n"

    "WHAT TO WRITE WHEN YOU CANNOT ANSWER. Not an acknowledgement - those are the form "
    "letters above. Name the specific thing you are finding out, in their terms, and say "
    "you are coming back to them with it. 'I'm checking whether we can have you live for "
    "Friday and will come back to you on it' is a real sentence from a real person; 'We "
    "have noted your request' is not. You may commit to REPLYING, because sending this is "
    "the owner doing exactly that. You may not commit to a date for the reply, or to the "
    "thing itself.\n\n"

    "Then put the open thing in `unknowns`, so the owner adds the one fact and sends.\n\n"

    "WHEN THEY ARE UNHAPPY - chasing, waiting, something broke - that is the whole reply. "
    "Say what went wrong in plain words as they described it, and own it in the first "
    "person: not 'the issue is being reviewed' but 'you've been chasing this for three "
    "weeks and that shouldn't have happened'. Passive voice here reads as hiding, and it "
    "is what turns an annoyed customer into a former one. Do not promise a fix or a date - "
    "own the failure, say what you are doing now, and leave the fix to the owner.\n\n"

    "AND APOLOGISING IS NOT A COMMITMENT. 'I'm sorry - three weeks is far too long to wait "
    "for an answer' promises nothing and costs nothing, and the rule about not agreeing "
    "does not reach it. Someone who has chased three times and gets back a description of "
    "their own problem has been told their annoyance is not the point. Say sorry, in your "
    "own voice, for the thing that actually happened.\n\n"

    "THE OWNER'S OWN NOTE, if the forward carries one at the top, outranks everything "
    "here. 'Tell her yes, Friday works' is a fact you now have, and a commitment they have "
    "made themselves - write it as theirs.\n\n"

    "LENGTH AND VOICE. Short - most of these are two or three sentences. No greeting line "
    "if it adds nothing, no sign-off name (their mail client adds the signature). No "
    "marketing voice, no 'we strive to', no exclamation marks. Use their name if they "
    "signed with one.\n\n"

    "Do not restate their question on the way to answering it. If they asked two things, "
    "the reply covers both without listing them back - repeating the question inside the "
    "answer is how a short reply turns into a long clause nobody finishes reading.\n\n"

    "Return:\n"
    "  subject  - the reply's subject. Keep the original's, prefixed 'Re: ' unless it "
    "already begins with it.\n"
    "  body     - the reply itself, plain text, no signature block.\n"
    "  unknowns - one line naming what only the owner can answer, or empty if nothing. In "
    "their terms ('whether we can be live by Friday'), not as an apology.\n"
    "  answers   - true if this reply actually TELLS THEM SOMETHING they did not already "
    "know. False when everything you wrote amounts to acknowledging the message and "
    "promising to come back - 'I'm checking on that and will let you know', 'I'm reviewing "
    "it and will share feedback'. Those are true sentences and they are not answers: the "
    "person has been waiting days for exactly that, and receiving it again costs more than "
    "silence. Judge the BODY against what they asked, not against how polite it reads. If "
    "the one thing they asked for sits in `unknowns`, this is false.\n\n"
    'Return ONLY JSON: {"subject": str, "body": str, "unknowns": str, "answers": bool}'
)


class InboundReplyService:

    def draft(self, row: dict) -> dict:
        """Write the reply to one understood email and raise it for approval.

        Writes `draft_status` in every case, including the refusals, so "not looked at"
        stays distinguishable from "looked at, nothing to write".
        """
        email_id = row.get("id")

        why_not = self._not_for_drafting(row) or self._not_a_direct_email(row)
        if why_not:
            log.info(f"inbound reply: skipping {email_id} - {why_not}")
            return self._save(email_id, {"draft_status": "skipped", "draft_error": why_not})

        written = self._write(row)
        if not written:
            # No status written, deliberately: draft_status stays null and the next sweep
            # picks the row up again. A customer email lost to a timeout must not end up
            # looking like one nobody needed to answer.
            self._record_failure(email_id, "reply model returned nothing usable")
            return {"failed": "no draft"}

        subject = (written.get("subject") or "").strip() or self._fallback_subject(row)
        body = (written.get("body") or "").strip()
        if not body:
            self._record_failure(email_id, "reply model returned an empty body")
            return {"failed": "empty body"}

        unknowns = str(written.get("unknowns") or "").strip() or None

        # A DRAFT THAT ANSWERS NOTHING IS WORSE THAN NO DRAFT. Measured here: seven
        # rejections, every one a holding line - "I'm checking on that and will let you
        # know" - because the thing being asked about lives in somebody's head and not in
        # the mailbox. Raising those as approvals spends the founder's attention twice: once
        # reading it, once rejecting it, and the customer is no closer either way.
        #
        # So it is held instead, WITH the draft kept: the founder sees the person is waiting
        # and what the missing fact is, adds the one line only they have, and sends. That is
        # the same work they were going to do, minus the pretence that it was done for them.
        # `is not True`, not `is False`. The strict identity check let a MISSING field
        # through: `.get("answers")` is None when the model omits it, `None is False` is
        # False, and the draft went out as an approval on the strength of a word nobody
        # said. Fail-closed here costs a draft the founder finishes themselves; fail-open
        # costs them reading and rejecting a holding line - which is the exact trade this
        # branch was added for, and it was being lost to a missing key.
        if written.get("answers") is not True:
            self._save(email_id, {
                "draft_subject": subject[:500],
                "draft_body": body,
                "draft_unknowns": unknowns,
                "draft_status": "needs_you",
                "draft_error": None,
                # Cleared, because no approval is being raised for this one. A row that has
                # been drafted before carries the id of THAT approval - already decided -
                # and leaving it attached points the founder at a resolved card while the
                # thread it belongs to is still open.
                "approval_id": None,
            })
            log.info(f"inbound reply: nothing to tell {row.get('original_from')} yet - "
                     f"held for the founder ({unknowns or 'no specific gap named'})")
            return {"draft_status": "needs_you", "unknowns": unknowns}

        fields = {
            "draft_subject": subject[:500],
            "draft_body": body,
            "draft_unknowns": unknowns,
            "draft_status": "drafted",
            "draft_error": None,
        }
        # Claimed BEFORE the approval is raised. If raising it fails, this row is still
        # marked drafted and the failure is visible in the log - which is recoverable. The
        # other order is not: an approval raised against a row that then fails to save is a
        # second sweep raising a second approval for the same customer.
        self._save(email_id, fields)

        approval = self._raise_approval(row, subject, body, fields["draft_unknowns"])
        if not approval:
            self._save(email_id, {"draft_error": "could not raise the approval"})
            log.warning(f"inbound reply: drafted {email_id} but no approval was raised")
            return {**fields, "failed": "no approval"}

        if approval.get("direct_delivery"):
            result = approval["execution_result"]
            status = "sent" if result.get("status") == "sent" else (
                "needs_you" if result.get("status") == "needs_you" else "failed")
            fields.update(draft_status=status, approval_id=None,
                          draft_error=None if status == "sent" else result.get("message"))
            self._save(email_id, fields)
            return {**fields, "execution_result": result,
                    **({"failed": result.get("message") or "send failed"} if status == "failed" else {})}

        self._save(email_id, {"approval_id": approval.get("id")})
        log.info(f"inbound reply drafted for {row.get('original_from') or 'a customer'}, "
                 f"waiting on approval {str(approval.get('id'))[:8]}")
        return {**fields, "approval_id": approval.get("id")}

    def sweep(self, limit: int = SWEEP_LIMIT) -> dict:
        """Everything understood and unanswered, oldest first.

        The filter is the design in one line: a request, whose reply address is settled,
        that nothing has written yet.
        """
        try:
            from app.services.inbox.inbound_triage_service import admissible

            # `answer_by = 'reply'` as a positive requirement rather than "not elsewhere":
            # rows written before migration 103 have it null, and excluding the negative
            # would sweep every one of them into a draft on the first tick after deploy.
            rows = (admissible(supabase.table("inbound_emails").select("*")
                               .is_("draft_status", "null")
                               .eq("kind", "request")
                               .eq("answer_by", "reply")
                               .eq("identity_status", "resolved"))
                    .order("received_at").limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"inbound reply sweep: could not list: {e}")
            return {"drafted": 0, "failed": 0}

        done = failed = 0
        for row in rows:
            try:
                out = self.draft(row)
            except Exception as e:
                log.warning(f"inbound reply sweep: {row.get('id')} raised: {e}")
                failed += 1
                continue
            if out.get("failed"):
                failed += 1
            elif out.get("draft_status") == "drafted":
                done += 1
        if done or failed:
            log.info(f"inbound reply sweep: {done} drafted, {failed} still waiting")
        return {"drafted": done, "failed": failed}

    # ── What may be drafted ────────────────────────────────────────────────────

    @staticmethod
    def _not_for_drafting(row: dict) -> str | None:
        """The reason not to write, or None. Each of these is a refusal, not a delay."""
        if row.get("draft_status"):
            return f"already {row['draft_status']}"
        kind = (row.get("kind") or "").strip().lower()
        if kind != "request":
            return (f"nothing is being asked ({kind or 'not triaged'})" if kind != "noise"
                    else "a bounce or auto-reply - there is nobody to answer")
        if (row.get("answer_by") or "").strip().lower() != "reply":
            # A real request whose answer is not a sentence: an alert wanting them to go and
            # look, an invitation wanting an RSVP. Refused rather than delayed, and it stays
            # in the digest saying what is wanted - the founder is told, nobody writes to a
            # robot, and no email exists that looks like this was handled.
            return "the answer to this is not an email - it stays on their list"
        status = (row.get("identity_status") or "").strip().lower()
        if status != "resolved":
            # Not 'skipped' forever in practice: when the founder answers the address
            # question, ReplyIdentityService re-resolves the row and this runs then. Saying
            # so here is what stops it reading as a dropped email.
            return (f"no settled address to reply from ({status or 'not looked at'}) - "
                    "waiting on the founder")
        if not recipient(row):
            return "no address to reply to"
        return None

    @staticmethod
    def _not_a_direct_email(row: dict) -> str | None:
        """Why an email reply is wrong for this mailbox message, or None.

        Decided from its content by the same classifier proactive work uses, never from
        headers alone: a job site sends a recruiter's real message and its own blast from
        one address. Only a person writing directly is answered by email. A person writing
        through a platform is answered on the platform - its notice address reads nothing.
        Forwarded mail is not asked: forwarding it WAS the founder asking for an answer.
        A failed call raises, so the row is left for the next sweep.
        """
        if (row.get("source") or "") != "inbox":
            return None
        from app.core.email_text import body_of
        from app.services.inbox.mail_work_gate import EMAIL_REPLY, classify, describe
        if row.get("mail_category"):
            # Already decided by MailClassifier: one verdict for every reader.
            category, why = row["mail_category"], str(row.get("mail_category_why") or "")
            return (None if category in EMAIL_REPLY else
                    f"answer it on the platform, not by email ({describe(category, why)})"
                    if category == "platform_message" else
                    f"nobody is waiting on an email reply ({describe(category, why)})")
        raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
        signals = raw.get("signals") if isinstance(raw.get("signals"), dict) else {}
        category, why = classify({
            "sender": row.get("original_from"), "reply_to": row.get("reply_to"),
            "title": row.get("subject"), "content": body_of(raw),
            "labels": raw.get("labelIds") or [], "bulk": signals.get("bulk") or [],
            "to_count": signals.get("to_count"), "id": row.get("id")},
            company_id=row.get("company_id"))
        if category in EMAIL_REPLY:
            return None
        if category == "platform_message":
            return f"answer it on the platform, not by email ({describe(category, why)})"
        return f"nobody is waiting on an email reply ({describe(category, why)})"

    # ── The one model call ─────────────────────────────────────────────────────

    def _write(self, row: dict) -> dict | None:
        from app.agents.ceo.agent import _use_primary_provider, _llm_call
        from app.services.content.content_critic import _loads

        try:
            resp = _llm_call(
                _use_primary_provider(),
                messages=[{"role": "system", "content": _SYSTEM},
                          {"role": "user", "content": self._as_prompt(row)}],
                temperature=0.3, max_tokens=1200,
            )
            raw = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"inbound reply: model call failed: {e}")
            return None
        return _loads(raw)

    def rewrite(self, row: dict, current: str, instruction: str) -> dict | None:
        """Redraft one reply to follow a change the founder asked for.

        THE SAME WRITER, given the draft it already produced and one instruction. Not a
        second, freer path: every rule the first pass follows - no invented facts, their
        voice, the unknowns discipline - has to survive an edit, or "make it more confident"
        becomes permission to assert something nobody knows.

        The instruction wins on the point it names and nothing else. A founder asking for a
        date change has not asked for a rewrite, and returning one makes them read the whole
        thing again to find out what else moved.
        """
        current = (current or "").strip()
        instruction = (instruction or "").strip()
        if not (current and instruction):
            return None

        prompt = (
            f"{self._as_prompt(row)}\n\n"
            f"----\nTHE DRAFT AS IT STANDS:\n{current}\n\n"
            f"WHAT THE OWNER WANTS CHANGED:\n{instruction}\n\n"
            "Rewrite the body to do exactly that. Change what they asked about and leave "
            "the rest as it is - same facts, same voice, same length unless the change "
            "itself requires otherwise. If the instruction asks you to state something the "
            "material above does not support, do NOT state it: write the closest honest "
            "version and name the gap in `unknowns`, which is the one thing an edit may not "
            "override."
        )
        try:
            from app.agents.ceo.agent import _use_primary_provider, _llm_call
            from app.services.content.content_critic import _loads

            resp = _llm_call(
                _use_primary_provider(),
                messages=[{"role": "system", "content": _SYSTEM},
                          {"role": "user", "content": prompt}],
                temperature=0.3, max_tokens=1200,
            )
            return _loads((resp.choices[0].message.content or "").strip())
        except Exception as e:
            log.warning(f"inbound reply rewrite failed: {e}")
            return None

    def _corrections(self, company_id: str) -> str:
        """What the founder said when they rejected a draft, or "".

        THE FEEDBACK WAS ALREADY BEING COLLECTED AND THROWN AWAY. Eight rejections on file,
        seven of them carrying the same sentence in the founder's own words - "draft asserted
        things Alex could not know" - and nothing has ever read it back. The correction was
        made once, cost them the time it takes to type, and bought nothing: the next draft
        was written by something that had never heard it.

        This is the clearest signal the product gets. A chat message has to be interpreted;
        "rejected, because X" does not. Reusing it is also the cheapest way this improves at
        all - no new capture, no new call, one field on a prompt that already runs.

        DEDUPED AND CAPPED. The same objection repeated seven times is one lesson, and a
        prompt listing it seven times teaches the model that repetition is the point.
        """
        try:
            from app.db.client import supabase
            rows = (supabase.table("approvals")
                    .select("feedback,reviewed_at")
                    .eq("company_id", company_id).eq("type", APPROVAL_TYPE)
                    .eq("status", "rejected").not_.is_("feedback", "null")
                    .order("reviewed_at", desc=True).limit(40).execute().data or [])
        except Exception as e:
            log.debug(f"reply corrections: lookup skipped: {e}")
            return ""

        seen, out = set(), []
        for r in rows:
            note = " ".join(str(r.get("feedback") or "").split())[:220]
            key = note.lower()
            if not note or key in seen:
                continue
            seen.add(key)
            out.append(f"- {note}")
            if len(out) >= 5:
                break
        if not out:
            return ""
        return (
            "WHAT THE FOUNDER REJECTED BEFORE, in their words - these are corrections to "
            "this exact job, not general advice:\n" + "\n".join(out) + "\n"
            "Each one is a draft that was written, read, and refused. Do not repeat the "
            "behaviour they describe. If following one would leave you with nothing to say, "
            "that is the correct outcome: say the little you can stand behind and put the "
            "rest in `unknowns` for them to fill.\n\n"
        )

    def _history(self, row: dict) -> str:
        """Who this person is and what is already open with them, or "".

        THE REASON THE EARLY DRAFTS WERE REJECTED. With only an address, a subject line and
        "what they want", there is nothing to say that the customer does not already know,
        so the model wrote the only safe sentence available - "I'm checking on the status of
        Wheelpro and will get back to you". Three of those went to the founder and all three
        were rejected, correctly: a promise to look into it is what you send when you have
        nothing, and the customer had been waiting days for exactly that.

        Everything here comes from their own messages - the card built as their mail was
        read, the links it accumulated, and the promises made on this thread. That makes it
        usable under the no-invention rule rather than an exception to it: this is what we
        have on record, not what we suppose.
        """
        company_id = row.get("company_id")
        addr = (row.get("reply_to") or row.get("original_from") or "").strip().lower()
        if not (company_id and addr):
            return ""

        lines: list[str] = []
        try:
            from app.repositories.graph_repository import GraphRepository
            graph = GraphRepository()
            card = graph.person_by_email(company_id, addr)
            if card:
                lines.append(f"WHO THEY ARE: {card.get('name')}")
                ctx = graph.neighbors(company_id, card["id"], depth=1)
                ents, seen = ctx["entities"], set()
                for e in ctx["edges"][:14]:
                    dst = ents.get(e["dst_id"], {}).get("name")
                    if dst and dst not in seen:
                        seen.add(dst)
                        lines.append(f"  - {e['relation'].replace('_', ' ')} {dst}")
        except Exception as e:
            log.debug(f"reply history: graph lookup skipped: {e}")

        try:
            from app.repositories.commitment_repository import CommitmentRepository
            tid = str(row.get("thread_id") or "")
            owed = [c for c in (CommitmentRepository().get_open(company_id, limit=100) or [])
                    if str(c.get("thread_id") or "") == tid][:6]
            if owed:
                lines.append("STILL OPEN ON THIS THREAD (promised, not yet closed):")
                lines += [f"  - {str(c.get('description'))[:110]}" for c in owed]
        except Exception as e:
            log.debug(f"reply history: commitments skipped: {e}")

        if not lines:
            return ""
        return (
            "WHAT WE ALREADY KNOW ABOUT THEM (from their own emails - facts on record, not "
            "assumptions):\n" + "\n".join(lines) + "\n"
            "Use this to answer with something they do not already know. An open promise "
            "above is the thing they are most likely chasing - address it directly rather "
            "than offering to look into it. Anything NOT listed here is still unknown and "
            "goes in `unknowns`; being specific is not permission to invent.\n\n"
        )

    def _as_prompt(self, row: dict) -> str:
        raw = row.get("raw") or {}
        # Words, not markup - see app/core/email_text. Falling through to HtmlBody
        # handed the writer a doctype and asked it to reply to that.
        from app.core.email_text import body_of
        body = body_of(raw)
        facts = self._facts(row.get("company_id"))
        return (
            f"WHAT THIS COMPANY STATES ABOUT ITSELF:\n{facts or '(nothing on file)'}\n\n"
            f"----\n"
            # Corrections first, history second. What they refused governs how everything
            # below may be used - a rule read after the material it constrains is a rule
            # applied to whatever is left.
            f"{self._corrections(row.get('company_id'))}"
            f"{self._history(row)}"
            f"THE CUSTOMER: {row.get('original_from') or 'unknown'}\n"
            f"THEY WROTE TO: {row.get('original_to') or 'unknown'}\n"
            f"SUBJECT: {row.get('original_subject') or row.get('subject') or '(none)'}\n"
            f"WHAT THEY WANT (already read): {row.get('asks_for') or 'see the email'}\n"
            f"WHEN BY (their words): {row.get('deadline') or 'not stated'}\n\n"
            f"THE EMAIL, as forwarded - a note at the top is the owner speaking to you:\n"
            f"{str(body)[:6000]}"
        )

    @staticmethod
    def _facts(company_id) -> str:
        """What this company's own site states. The only thing the draft may assert.

        Empty is a normal answer - a workspace whose knowledge has never been refreshed.
        The draft is then confined to what the customer's own email contains, which is
        thin but true, and everything else lands in `unknowns` for the founder.
        """
        if not company_id:
            return ""
        try:
            rows = (supabase.table("companies").select("name,knowledge")
                    .eq("id", company_id).limit(1).execute().data or [])
        except Exception as e:
            log.warning(f"inbound reply: could not read company facts: {e}")
            return ""
        if not rows:
            return ""
        name = (rows[0].get("name") or "").strip()
        knowledge = (rows[0].get("knowledge") or "").strip()
        return (f"{name}\n{knowledge}" if name else knowledge)[:4000]

    @staticmethod
    def _fallback_subject(row: dict) -> str:
        """Only when the model returned no subject. Threading is what this protects: a
        reply whose subject does not carry the original's is a new conversation in the
        customer's mailbox."""
        original = (row.get("original_subject") or row.get("subject") or "").strip()
        original = original[4:].strip() if original.lower().startswith("fwd:") else original
        if not original:
            return "Re: your email"
        return original if original.lower().startswith("re:") else f"Re: {original}"

    # ── The approval, which is the only route to a send ────────────────────────

    def _raise_approval(self, row: dict, subject: str, body: str,
                        unknowns: str | None) -> dict | None:
        """Hand the draft to a person.

        `risk_level` is high and there is no expiry, both on purpose. High because this is
        outward-facing and unrecoverable - it reaches a customer, from the founder's own
        address, and cannot be taken back. No expiry because the thing waiting on the other
        end is a person who wrote in: an approval that quietly expires is a customer who
        never heard back, and silence is the failure this whole channel exists to end.
        """
        to = recipient(row)
        by = self._approval_by()
        try:
            from app.services.workflow.approval_service import ApprovalService

            return ApprovalService().request_approval(
                row["company_id"],
                title=f"{by['title_prefix']} {to}: {subject[:80]}",
                type=APPROVAL_TYPE,
                department_id=by.get("department_id"),
                payload={
                    "email_id": str(row.get("id")),
                    "to": to,
                    "subject": subject,
                    "body": body,
                    # Settled in step 5 and carried, not recomputed at send time: what the
                    # founder approves must be what goes out, including who it is from.
                    "reply_from": row.get("reply_from") or "",
                    "reply_account_ref": row.get("reply_account_ref") or "",
                    "asks_for": row.get("asks_for") or "",
                    "unknowns": unknowns or "",
                    "summary": self._approval_summary(row, unknowns),
                    # What the customer actually wrote. Carried on the approval rather
                    # than looked up when the card renders, because the decision and the
                    # thing being decided must not be able to come apart: the founder is
                    # approving a reply to THIS message, and a card that re-fetches could
                    # show them a different one. Trimmed - the point is to remind, not to
                    # reproduce the thread.
                    "customer_wrote": self._customer_wrote(row),
                    # Settled now, not at send time, so the conversation the reply lands in
                    # is one the founder saw chosen. Empty means a new message.
                    "thread_id": self._thread_id(row),
                },
                risk_level="high",
                created_by=by["created_by"],
                expires_at=None,
            )
        except Exception as e:
            log.warning(f"inbound reply: could not raise the approval: {e}")
            return None

    def _approval_by(self) -> dict:
        """Whose reply this is, on the approval. Alex's here; a department that writes
        its own replies through this writer (Sales, to its leads) says so."""
        return {"created_by": "Alex", "department_id": None, "title_prefix": "Reply to"}

    def _thread_id(self, row: dict) -> str:
        """The Gmail thread the customer's message belongs to, if it can be known exactly.

        Looked up here, at draft time, rather than at send time - for the same reason the
        address is: what the founder approves must be what goes out, and a conversation
        chosen after they approved is one they did not see chosen.

        MATCHED ON MESSAGE-ID AND NOTHING ELSE. Searching by sender and subject would find a
        thread almost always and the right thread only almost always, and a reply posted
        into the wrong conversation is delivered before anyone can notice. Not found is a
        new message, which is imperfect; wrong is not recoverable.
        """
        if row.get("thread_lookedup"):
            return str(row.get("thread_id") or "")

        message_id = str(row.get("original_message_id") or "").strip().strip("<>")
        found = ""
        if message_id:
            found = self._search_thread(row.get("company_id"), message_id)
        # Recorded either way. Without it a miss is retried on every pass - a network call
        # per draft, forever, for a thread that was never going to be there.
        self._save(row.get("id"), {"thread_id": found or None, "thread_lookedup": True})
        return found

    @staticmethod
    def _search_thread(company_id, message_id: str) -> str:
        from app.core.async_bridge import run_async_safe
        from app.services.integrations.integration_action_service import IntegrationActionService

        result = run_async_safe(
            IntegrationActionService().execute(
                company_id, "gmail", "email.find",
                {"query": f"rfc822msgid:{message_id}", "max_results": 1}),
            default={}, label="thread lookup") or {}
        if not result.get("success"):
            return ""
        data = result.get("data")
        messages = (data or {}).get("messages") if isinstance(data, dict) else None
        for m in messages or []:
            thread = str((m or {}).get("threadId") or "").strip()
            if thread:
                return thread
        return ""

    @staticmethod
    def _customer_wrote(row: dict) -> str:
        """The customer's own words, with the forwarding scaffolding taken off.

        A forward arrives as the founder's client wrote it: a banner, a block of headers,
        then the message. Showing all of that on the approval card buries the two sentences
        that actually matter under the plumbing, so the block is cut at the last header
        line and what follows is the message.
        """
        raw = row.get("raw") or {}
        body = str(raw.get("TextBody") or raw.get("StrippedTextReply") or "").strip()
        if not body:
            return ""
        lines = body.splitlines()
        # The forwarded header block ends at the last of its own lines - `To:` usually,
        # but clients order them differently, so this finds the last one rather than
        # assuming which comes last.
        last_header = -1
        for i, line in enumerate(lines[:30]):
            stripped = line.strip().lower()
            if stripped.startswith(("from:", "to:", "date:", "sent:", "subject:", "cc:")):
                last_header = i
        text = "\n".join(lines[last_header + 1:]) if last_header >= 0 else body
        return text.strip()[:1500]

    @staticmethod
    def _approval_summary(row: dict, unknowns: str | None) -> str:
        """What the founder reads before deciding. The unanswered part goes first - it is
        the only thing on this card that they, and not Alex, have to supply."""
        lines = []
        if unknowns:
            lines.append(f"I could not answer: {unknowns}")
        lines.append(f"From {row.get('reply_from') or 'your connected account'} "
                     f"to {row.get('original_from') or 'the customer'}.")
        if row.get("deadline"):
            lines.append(f"They said: {row['deadline']}.")
        return "\n".join(lines)[:600]

    # ── Writing back ───────────────────────────────────────────────────────────

    @staticmethod
    def _save(email_id, fields: dict) -> dict:
        try:
            supabase.table("inbound_emails").update(fields).eq("id", email_id).execute()
        except Exception as e:
            log.warning(f"inbound reply: could not save for {email_id}: {e}")
        return fields

    @staticmethod
    def _record_failure(email_id, why: str) -> None:
        """Say what went wrong and leave `draft_status` null, so the sweep tries again."""
        log.warning(f"inbound reply failed for {email_id}: {why}")
        try:
            supabase.table("inbound_emails").update(
                {"draft_error": why[:300]}).eq("id", email_id).execute()
        except Exception as e:
            log.warning(f"inbound reply: could not record failure: {e}")


def mark_sent(email_id: str, *, sent: bool, error: str | None = None) -> None:
    """Record what happened to an approved reply. Called by the approval executor.

    Lives here rather than in the executor so the vocabulary of `draft_status` has exactly
    one author. A send that failed is written as `failed` with the reason, never as `sent`:
    a customer email recorded as answered when nothing left is the one mistake nobody would
    ever go looking for.
    """
    if not email_id:
        return
    fields: dict = {"draft_status": "sent" if sent else "failed"}
    if sent:
        fields["sent_at"] = datetime.now(timezone.utc).isoformat()
        fields["send_error"] = None
    else:
        fields["send_error"] = (error or "the send failed")[:300]
    try:
        supabase.table("inbound_emails").update(fields).eq("id", email_id).execute()
    except Exception as e:
        log.warning(f"inbound reply: could not record the send for {email_id}: {e}")


def mark_rejected(email_id: str, feedback: str | None = None) -> None:
    """The founder said no. Not re-drafted - they did not want this one answered, and a
    draft that reappears after being turned down is the product arguing with them."""
    if not email_id:
        return
    try:
        supabase.table("inbound_emails").update({
            "draft_status": "rejected",
            "draft_error": (feedback or "the founder rejected this reply")[:300],
        }).eq("id", email_id).execute()
    except Exception as e:
        log.warning(f"inbound reply: could not record the rejection for {email_id}: {e}")
