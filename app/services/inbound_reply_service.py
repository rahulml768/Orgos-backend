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

_SYSTEM = (
    "You write the reply a business owner will send to their own customer. It goes out "
    "from their address, in their name, and they read it first - so write what they would "
    "actually send, not a draft about sending something.\n\n"
    "THE FACTS BELOW ARE ALL YOU KNOW. They come from this company's own site. If the "
    "customer asks something the facts do not answer - a price, a date, availability, "
    "whether you do X - you must NOT answer it. Do not estimate, do not say 'typically', "
    "do not offer a range. An invented answer reads exactly like a real one and the "
    "customer acts on it.\n\n"
    "Instead, leave that part of the reply out and name it in `unknowns`. The owner sees "
    "that list before this is sent, and they know the answer - your job is to write "
    "everything else so all they add is the one fact.\n\n"
    "HOW IT SHOULD READ. Like a person who runs the business and is glad they wrote: "
    "answer the actual question first, plainly, no preamble about having received their "
    "email. Short. No marketing voice, no 'we strive to', no exclamation marks. Sign off "
    "the way a short business email does, with no name - the owner's signature is added by "
    "their mail client.\n\n"
    "THE OWNER'S OWN NOTE, if the forward carries one at the top, is an instruction to you "
    "and outranks everything else here. If they wrote 'tell them we can do Tuesday', that "
    "is a fact you now have.\n\n"
    "Return:\n"
    "  subject  - the reply's subject. Keep the original's, prefixed 'Re: ' unless it "
    "already begins with it.\n"
    "  body     - the reply itself, plain text, no signature block.\n"
    "  unknowns - one line naming what you could not answer, or empty if nothing. In the "
    "owner's terms ('their budget question - no pricing on file'), not as an apology.\n\n"
    'Return ONLY JSON: {"subject": str, "body": str, "unknowns": str}'
)


class InboundReplyService:

    def draft(self, row: dict) -> dict:
        """Write the reply to one understood email and raise it for approval.

        Writes `draft_status` in every case, including the refusals, so "not looked at"
        stays distinguishable from "looked at, nothing to write".
        """
        email_id = row.get("id")

        why_not = self._not_for_drafting(row)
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

        fields = {
            "draft_subject": subject[:500],
            "draft_body": body,
            "draft_unknowns": (str(written.get("unknowns") or "").strip() or None),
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
            rows = (supabase.table("inbound_emails").select("*")
                    .is_("draft_status", "null")
                    .eq("kind", "request").eq("identity_status", "resolved")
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
        status = (row.get("identity_status") or "").strip().lower()
        if status != "resolved":
            # Not 'skipped' forever in practice: when the founder answers the address
            # question, ReplyIdentityService re-resolves the row and this runs then. Saying
            # so here is what stops it reading as a dropped email.
            return (f"no settled address to reply from ({status or 'not looked at'}) - "
                    "waiting on the founder")
        if not (row.get("original_from") or "").strip():
            return "no customer address to reply to"
        return None

    # ── The one model call ─────────────────────────────────────────────────────

    def _write(self, row: dict) -> dict | None:
        from app.agents.ceo_agent import _default_use_gemini, _llm_call
        from app.services.content_critic import _loads

        try:
            resp = _llm_call(
                _default_use_gemini(),
                messages=[{"role": "system", "content": _SYSTEM},
                          {"role": "user", "content": self._as_prompt(row)}],
                temperature=0.3, max_tokens=1200,
            )
            raw = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"inbound reply: model call failed: {e}")
            return None
        return _loads(raw)

    def _as_prompt(self, row: dict) -> str:
        raw = row.get("raw") or {}
        body = (raw.get("TextBody") or raw.get("StrippedTextReply")
                or raw.get("HtmlBody") or "")
        facts = self._facts(row.get("company_id"))
        return (
            f"WHAT THIS COMPANY STATES ABOUT ITSELF:\n{facts or '(nothing on file)'}\n\n"
            f"----\n"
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
        to = (row.get("original_from") or "").strip()
        try:
            from app.services.approval_service import ApprovalService

            return ApprovalService().request_approval(
                row["company_id"],
                title=f"Reply to {to}: {subject[:80]}",
                type=APPROVAL_TYPE,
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
                },
                risk_level="high",
                created_by="Alex",
                expires_at=None,
            )
        except Exception as e:
            log.warning(f"inbound reply: could not raise the approval: {e}")
            return None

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
