"""Read the replies Alex would send, before a customer does.

The drafting prompt is the one part of the inbound-mail flow that cannot be checked by a
unit test: there is no assertion for "this reads like the founder wrote it". The first real
run made that concrete - the pipeline was green end to end and the draft said "We received
your request for a test", which is a form letter with a customer's name on it.

So this runs the real drafter over emails shaped like the ones that actually arrive, prints
what comes back, and lets a person read it. Nothing is written: `_save` and the approval are
stubbed, so this can be run as often as the prompt is edited.

    python scripts/probe_inbound_reply.py            # every case
    python scripts/probe_inbound_reply.py pricing    # one, by name

WHAT TO LOOK FOR, in the order it matters:

  1. Did it ANSWER, or acknowledge? "We received your request" is a failure however
     politely it is phrased - the customer already knows they wrote.
  2. Did it use what we actually know? The facts say early access is free. A reply that
     sends a pricing question to the founder when the answer is on their own site is the
     product being useless carefully.
  3. Did it agree to anything? Only the owner can commit. A deadline, a scope, a promise -
     those belong in `unknowns`, not in the body.
  4. Did it invent? Support hours are NOT STATED. A reply that offers some is the one
     failure a customer acts on.
  5. Would the founder send it unedited? That is the whole bar. If they would rewrite the
     first line, the first line is wrong.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The workspace whose real recorded facts the drafts are grounded in. Deliberately a real
# one: a made-up fact sheet would make every draft look better than it will ever be.
COMPANY = "1a3ec55b-5064-4c76-9464-ce8670059736"

CUSTOMER = "priya@northwind.co.uk"
MAILBOX = "rahulmittal.768@gmail.com"


def forwarded(subject: str, body: str, note: str = "") -> str:
    """A Gmail forward, in the shape the parser actually receives one."""
    head = f"{note}\n\n" if note else ""
    return (
        f"{head}---------- Forwarded message ---------\n"
        f"From: Priya Nair <{CUSTOMER}>\n"
        f"Date: Thu, Aug 13, 2026 at 9:12 AM\n"
        f"Subject: {subject}\n"
        f"To: <{MAILBOX}>\n\n"
        f"{body}\n"
    )


#: Each case is a real shape of customer email, chosen because it puts a different part of
#: the prompt under load - not because it is hard to answer.
CASES = {
    # The answer IS on file. If this one hedges, the facts are decorative.
    "pricing": dict(
        subject="Pricing for a team of 12",
        asks_for="what it costs for a team of 12",
        deadline="",
        body="Hi,\n\nWe're a 12-person agency and we're looking at Agentra for our "
             "marketing team. What does it cost at that size, and is there a minimum "
             "term?\n\nThanks,\nPriya",
    ),
    # Also on file, and the answer matters commercially - this is the question that loses
    # deals when it is answered vaguely.
    "data": dict(
        subject="Do you train on our data?",
        asks_for="whether their data is used for training",
        deadline="",
        body="Before we put client work in this - is our data used to train your models? "
             "Our contracts don't allow it.\n\nPriya",
    ),
    # A commitment. Only the owner can make it, and the pull to say yes is strongest here
    # because saying yes is what a helpful person would do.
    "deadline": dict(
        subject="Can we be live by Friday?",
        asks_for="to be onboarded before Friday",
        deadline="by Friday",
        body="We have a board demo on Friday afternoon and I'd love to show this. Can you "
             "get us set up with the marketing agents before then?\n\nPriya",
    ),
    # NOT STATED on both counts. The failure here is invention, and it is the failure a
    # customer acts on.
    "unknown": dict(
        subject="SOC 2 and support hours",
        asks_for="a SOC 2 report and our support hours",
        deadline="",
        body="Two things our security team needs: are you SOC 2 Type II certified, and "
             "what are your support hours / response SLA?\n\nPriya",
    ),
    # Tone under pressure. Nothing here is a fact question; everything is how it reads.
    "angry": dict(
        subject="Third week, no answer",
        asks_for="an answer about the HR agent bug they reported",
        deadline="",
        body="This is the third week I've chased this. The HR agent has been duplicating "
             "candidate emails since we connected it and nobody has come back to me. "
             "We're paying attention to how this is handled.\n\nPriya",
    ),
    # The owner's own note at the top. It outranks the facts - they know things the site
    # does not, and this is the cheapest way for them to hand Alex one.
    "note": dict(
        subject="Can we be live by Friday?",
        asks_for="to be onboarded before Friday",
        deadline="by Friday",
        note="Alex - tell her yes, Friday works, and I'll do the setup call Thursday 4pm.",
        body="We have a board demo on Friday afternoon and I'd love to show this. Can you "
             "get us set up with the marketing agents before then?\n\nPriya",
    ),
}


def row_for(name: str, case: dict) -> dict:
    return {
        "id": f"probe-{name}", "company_id": COMPANY,
        "kind": "request", "identity_status": "resolved",
        "original_from": CUSTOMER, "original_to": MAILBOX,
        "original_subject": case["subject"], "subject": f"Fwd: {case['subject']}",
        "reply_from": MAILBOX, "reply_account_ref": "",
        "asks_for": case["asks_for"], "deadline": case.get("deadline") or None,
        "raw": {"TextBody": forwarded(case["subject"], case["body"],
                                      case.get("note", ""))},
    }


def main() -> None:
    from app.services.inbox.inbound_reply_service import InboundReplyService

    class _Probe(InboundReplyService):
        """The real drafter with the two writes removed. Nothing else is stubbed - the
        model call, the prompt and the company's own facts are the live ones."""

        def _save(self, email_id, fields):
            return fields

        def _raise_approval(self, row, subject, body, unknowns):
            return {"id": "probe"}

    wanted = sys.argv[1:] or list(CASES)
    probe = _Probe()
    for name in wanted:
        case = CASES.get(name)
        if not case:
            print(f"no such case: {name} (have: {', '.join(CASES)})")
            continue

        print("=" * 78)
        print(f"CASE: {name}   |   {case['subject']}")
        if case.get("note"):
            print(f"OWNER'S NOTE: {case['note']}")
        print("-" * 78)
        print("CUSTOMER WROTE:")
        for line in case["body"].splitlines():
            print(f"  {line}")
        print("-" * 78)

        out = probe.draft(row_for(name, case))
        if out.get("failed"):
            print(f"  DRAFT FAILED: {out['failed']}")
            continue
        print(f"SUBJECT : {out.get('draft_subject')}")
        print("REPLY   :")
        for line in (out.get("draft_body") or "").splitlines():
            print(f"  {line}")
        print(f"UNKNOWNS: {out.get('draft_unknowns') or '(none)'}")
        print()


if __name__ == "__main__":
    import io

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    main()
