"""
The part of proactive work that is specific to a promise the founder made.

ProactiveWorkService owns the queue: claiming, leases, retries, persistence, delivery.
This module owns what a PROMISE needs on top of that, so the queue stays one thing:

  brief         what Alex is asked to prepare for each kind of promise;
  team          what Alex's teammates delivered for it, read from his delegations;
  the email     the message that keeps the promise, validated before anyone sees it;
  the send      the approval that sends it, from the mailbox the promise came from.

Nothing here sends anything. The only way a message leaves is the founder approving it,
and the approval is executed by ApprovalService._execute_promise_reply.
"""

from __future__ import annotations

import re

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: The approval type that sends a promised email. Executed by
#: ApprovalService._execute_promise_reply.
APPROVAL_TYPE = "promise_reply"

PROMISE_BRIEF = """
THIS SOURCE IS A PROMISE THE FOUNDER MADE in their own sent email (source.promise, with
their exact words in source.quote). Treat it as the founder's instruction to you: get the
promised thing made, finished enough that they only have to review and send it.

Work exactly as you would if they had asked in chat. Hand it to the teammates whose craft
it needs with delegate_to_specialist or delegate_to_department - several of them, across
departments, when it needs several (a deck from the presentation specialist and its
visuals from the designer; a proposal from sales built on an analyst's numbers). Brief
each one fully: what to make, for whom, what the recipient asked for in the thread. Or do
it yourself when no teammate's craft would make it better - a reply, a meeting proposal,
an intro or a short answer is an email in the founder's voice and is yours.
- deliverable: the document, analysis, deck or numbers - the content, not an outline.
  Mark any figure nobody can source as a placeholder to fill.
- reply: the answer the founder promised to come back with.
- meeting: a proposal of times. Use ONLY times listed in source.open_slots; if there are
  none, say so and do not propose times. Never invent availability.
- intro: a double-opt-in introduction.
- other: whatever concrete preparation the promise calls for, or no_work.
Read source.latest_thread first: if the founder already delivered it, or the other side
withdrew the need, return no_work without delegating anything.

Your markdown starts with the promise, the recipient and the due date, then who made what
and anything you added yourself. Do NOT copy your teammates' work into it: what each of
them delivered is attached below yours automatically.

ALSO RETURN "email" when a message to source.counterparty is what keeps this promise:
{"subject": "...", "body": "..."}. The body is plain text in the founder's voice, signed
as the founder, and complete on its own - no attachments exist, so put the promised content
in the body itself (drawing on what your teammates made) or leave "email" out. A deck or
file in the founder's Drive is theirs to share: leave "email" out for it. Leave "email"
out, rather than writing a placeholder like [date] or [figure], whenever something only
the founder knows is missing. The founder sends it; you never do.
"""

#: A bracketed blank the founder would have to fill before sending: [date], [Name], {x}.
_PLACEHOLDER = re.compile(r"\[[^\]\n]{1,40}\]|\{\{?[^}\n]{1,40}\}?\}|\bTBD\b|\bXX+\b")

#: How many teammates one promise may put to work. Enough for a deck plus its visuals
#: plus the numbers behind them, across departments; bounded because nobody is watching.
MAX_DELEGATIONS = 3


def _plain(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def specialists_work(delegations: list, already: str) -> list[tuple[str, str]]:
    """(who, what they wrote) for each specialist whose work the director did not pass on.

    A director hands a job to two specialists and writes one answer. Measured, with nobody
    watching: the content writer wrote the launch announcement, the director's answer was
    "the launch announcement copy is now complete and ready for founder review", and the
    copy stopped there - the founder was told it existed and given nothing to read.

    What a specialist wrote is kept unless the director's answer already carries it. That
    is a containment check on the text itself, not a judgement about quality: the opening
    of their work is either in what the founder is about to read, or it is not.
    """
    out: list[tuple[str, str]] = []
    carried = _plain(already)
    for d in delegations or []:
        if not isinstance(d, dict):
            continue
        text = str(d.get("output") or "").strip()
        deeper = specialists_work(d.get("delegations") or [], already + "\n" + text)
        if len(text) >= 80 and _plain(text)[:160] not in carried:
            role = str(d.get("to") or "").replace("_", " ").strip()
            name = str(d.get("name") or "").strip()
            who = f"{name} ({role})" if name and role and name.lower() != role.lower() else (
                name or role or "A specialist")
            out.append((who, text))
            carried += " " + _plain(text)
        out.extend(deeper)
    return out


def team_work(actions: list) -> dict:
    """What Alex's teammates delivered for this promise, read from his delegation actions.

    Returns {"makers": ["Morgan (presentation specialist), Marketing", ...], "sections":
    markdown with each teammate's delivered work, "files": their artifacts}. Read from the
    actions rather than from Alex's summary of them, so what the founder gets is what was
    made, not a paraphrase of it - and that includes what a director's own specialists
    wrote, when the director's answer only says that they wrote it.
    """
    makers: list[str] = []
    sections: list[str] = []
    files: list[dict] = []
    seen_files: set[str] = set()
    for action in actions or []:
        if not isinstance(action, dict) or action.get("type") != "department_delegated":
            continue
        name = str(action.get("agent") or "").strip()
        role = str(action.get("role") or "").replace("_", " ").strip()
        if name and role and name.lower() != role.lower():
            who = f"{name} ({role})"
        else:
            who = name or role or "A teammate"
        if action.get("department"):
            who += f", {action['department']}"
        if who not in makers:
            makers.append(who)
        text = str(action.get("deliverable") or "").strip()
        if text:
            sections.append(f"## From {who}\n\n{text}")
        for person, wrote in specialists_work(action.get("delegations") or [], text):
            sections.append(f"### {person} wrote\n\n{wrote}")
        for f in action.get("files") or []:
            url = f.get("url") if isinstance(f, dict) else None
            if url and url not in seen_files:
                seen_files.add(url)
                files.append(f)
        # The pictures the team made are its work too. Left out, a step asking for "two
        # teaser graphics" was checked against a reply describing them and no file, and four
        # images made in that run were judged not there.
        for a in action.get("assets") or []:
            if not isinstance(a, dict):
                continue
            url = a.get("url") or (f"/api/v1/assets/{a['asset_id']}/file" if a.get("asset_id") else "")
            if url and url not in seen_files:
                seen_files.add(url)
                platform = str(a.get("platform") or "image")
                files.append({"name": f"{platform} image", "title": a.get("prompt") or f"{platform} image",
                              "report_type": "image", "url": url, "asset_id": a.get("asset_id")})
    return {"makers": makers, "sections": "\n\n".join(sections), "files": files}


def valid_email(value) -> dict | None:
    """A sendable email, or None. Never a partial one.

    A placeholder is refused rather than sent for approval: a founder skimming an approval
    on their phone approves "[date]" as readily as a date, and the customer receives it.
    """
    if not isinstance(value, dict):
        return None
    subject = str(value.get("subject") or "").strip()
    body = str(value.get("body") or "").strip()
    if not (3 <= len(subject) <= 200 and 40 <= len(body) <= 8000):
        return None
    if _PLACEHOLDER.search(subject) or _PLACEHOLDER.search(body):
        return None
    return {"subject": subject, "body": body}


def sending_account(company_id: str, email_id: str | None) -> str | None:
    """Which connected mailbox the promise was made from, or None when that is unclear.

    Returned as the `account_ref` the integration layer understands ("" is the default
    connected account). None means refuse to raise a send: a reply from a different
    mailbox than the promise reads as a stranger answering.
    """
    states = [s for s in (supabase.table("gmail_sync_state").select("account_ref,enabled")
                          .eq("company_id", company_id).execute().data or [])
              if s.get("enabled")]
    if not states:
        return None
    refs = {str(s.get("account_ref") or "") for s in states}
    if email_id:
        rows = (supabase.table("inbound_emails").select("forwarded_by")
                .eq("company_id", company_id).eq("id", email_id).limit(1).execute().data or [])
        # The sync writes a sent row's mailbox as its account_ref. Only a NON-EMPTY match
        # identifies it: with the default account the field holds the recipient instead.
        read_from = str((rows[0] if rows else {}).get("forwarded_by") or "")
        if read_from and read_from in refs:
            return read_from
    if len(states) == 1:
        return str(states[0].get("account_ref") or "")
    return None


def raise_send_approval(company_id: str, job: dict) -> dict:
    """The one approval that sends this promise's email. Returns {"approval_id"} or {"reason"}.

    Idempotent across delivery retries: an approval already raised for this job - recorded
    on the job, or found by its payload after a crash between the two writes - is reused.
    """
    source = job.get("source") or {}
    email = valid_email(job.get("email_draft"))
    to = str(source.get("counterparty") or "").strip()
    if not email or not to:
        return {"reason": "no sendable email"}
    if job.get("approval_id"):
        return {"approval_id": job["approval_id"]}
    existing = (supabase.table("approvals").select("id")
                .eq("company_id", company_id).eq("type", APPROVAL_TYPE)
                .eq("payload->>work_id", str(job["id"])).limit(1).execute().data or [])
    if existing:
        return {"approval_id": existing[0]["id"]}
    account = sending_account(company_id, source.get("email_id"))
    if account is None:
        return {"reason": "could not tell which of your mailboxes this promise was made from"}
    from app.services.workflow.approval_service import ApprovalService
    who = source.get("counterparty_name") or to
    row = ApprovalService().request_approval(
        company_id, f"Send to {who}: {email['subject']}"[:200], APPROVAL_TYPE, {
            "work_id": str(job["id"]),
            "commitment_id": source.get("id"),
            "to": to,
            "to_name": source.get("counterparty_name"),
            "subject": email["subject"],
            "body": email["body"],
            "thread_id": source.get("thread_id"),
            "reply_account_ref": account,
            "reply_from": account,
            "promised": source.get("quote") or source.get("promise"),
            "due_date": source.get("due_date"),
            "summary": f"Keeps your promise to {who}: {source.get('promise') or ''}"[:600],
        }, risk_level="medium", created_by="Alex")
    if not row or not row.get("id"):
        return {"reason": "the approval could not be created"}
    return {"approval_id": row["id"]}
