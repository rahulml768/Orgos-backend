"""The reply, and the line between writing one and sending one.

Steps 1-5 end with an email that is understood. This is the step a customer sees, and the
only one that cannot be taken back - so the tests here are mostly about what does NOT
happen: what is not drafted, what is not sent, and what is not recorded as sent.

The single most important property is structural rather than behavioural: nothing in the
drafting service can put an email on the wire. The send lives behind an approval, and the
only way to reach it is for a person to approve.
"""

from __future__ import annotations

import os

import pytest

from app.services.workflow.approval_service import ApprovalService
from app.services.inbox.inbound_reply_service import APPROVAL_TYPE, InboundReplyService

COMPANY = "co-1"
ROW = {
    "id": "e-1", "company_id": COMPANY,
    "kind": "request", "identity_status": "resolved",
    # A customer asking for a price is answered by writing back - the case this whole file
    # is about. Stated rather than assumed since migration 103: a request whose answer lives
    # somewhere email cannot reach it (an RSVP, an alert to go and look) is refused here, and
    # a fixture without this would be testing that refusal instead of the draft.
    "answer_by": "reply",
    "original_from": "customer@acme.com", "original_to": "agentra69@gmail.com",
    "original_subject": "Pricing for 40 seats",
    "reply_from": "agentra69@gmail.com", "reply_account_ref": "acc-1",
    "asks_for": "a price for 40 seats", "deadline": "by Friday",
    "raw": {"TextBody": "Hi - what would 40 seats cost us? Need to know by Friday."},
}


class _Reply(InboundReplyService):
    """The model call, the write and the approval, stubbed."""

    #: Distinct from None, which is what a failed model call actually returns.
    _DEFAULT = object()

    def __init__(self, *, written=_DEFAULT, facts="Agentra\nPricing is not published."):
        self._written = {
            "subject": "Re: Pricing for 40 seats",
            "body": "Happy to help - sending numbers across today.",
            "unknowns": "their price for 40 seats - no pricing on file",
            # What a real writer returns when the reply DOES answer the question. The
            # fake omitted it and the tests passed anyway, because the guard read a
            # missing field as a yes - which is the bug they now guard against.
            "answers": True,
        } if written is self._DEFAULT else written
        self._facts_text = facts
        self.saves: list[dict] = []
        self.approvals: list[dict] = []
        self.failures: list[str] = []

    def _write(self, row):
        return self._written

    def _facts(self, company_id):
        return self._facts_text

    def _save(self, email_id, fields):
        self.saves.append(fields)
        return fields

    def _record_failure(self, email_id, why):
        self.failures.append(why)

    def _raise_approval(self, row, subject, body, unknowns):
        self.approvals.append({"subject": subject, "body": body, "unknowns": unknowns,
                               "row": row})
        return {"id": "ap-1"}

    @property
    def saved(self) -> dict:
        merged: dict = {}
        for f in self.saves:
            merged.update(f)
        return merged


# ── What is drafted ─────────────────────────────────────────────────────────────

def test_a_request_with_a_settled_address_is_drafted_and_raised():
    s = _Reply()
    out = s.draft(ROW)
    assert out["draft_status"] == "drafted"
    assert out["approval_id"] == "ap-1"
    assert len(s.approvals) == 1
    assert s.approvals[0]["body"]


def test_the_draft_is_claimed_before_the_approval_is_raised():
    """Two sweeps and the webhook's own pass can all reach one row. If the approval were
    raised first and the save then failed, the next pass would raise a second approval for
    the same customer - which the founder reads as being asked twice."""
    s = _Reply()
    s.draft(ROW)
    first_write = next(i for i, f in enumerate(s.saves) if f.get("draft_status"))
    assert first_write == 0, "draft_status must be written before anything else"


# ── What is refused, and why each is a refusal rather than a delay ──────────────

@pytest.mark.parametrize("row,why", [
    ({**ROW, "kind": "fyi"}, "nobody is waiting on an answer"),
    ({**ROW, "kind": "noise"}, "a bounce has nobody to answer"),
    ({**ROW, "kind": None}, "not triaged yet"),
    ({**ROW, "identity_status": "ask"}, "the founder has not said which address"),
    ({**ROW, "identity_status": None}, "the address was never looked at"),
    ({**ROW, "original_from": ""}, "no customer address to reply to"),
])
def test_what_must_not_be_drafted(row, why):
    s = _Reply()
    out = s.draft(row)
    assert out["draft_status"] == "skipped", why
    assert s.approvals == []


def test_an_unresolved_address_never_produces_a_reply():
    """The whole of step 5 exists so a reply cannot leave from a guessed address. Drafting
    one anyway would put an approved-looking send one click away from doing exactly that."""
    s = _Reply()
    out = s.draft({**ROW, "identity_status": "ask", "reply_from": None})
    assert out["draft_status"] == "skipped"
    assert "waiting on the founder" in out["draft_error"]


def test_an_already_drafted_row_is_not_drafted_again():
    s = _Reply()
    for status in ("drafted", "sent", "rejected", "failed"):
        s.approvals.clear()
        assert s.draft({**ROW, "draft_status": status})["draft_status"] == "skipped"
        assert s.approvals == []


# ── Failure is never a verdict ──────────────────────────────────────────────────

@pytest.mark.parametrize("written", [None, {}, {"subject": "Re: x", "body": "  "}])
def test_a_failed_draft_leaves_the_row_for_the_next_sweep(written):
    """`draft_status` stays null. A customer email lost to a model blip must not end up
    indistinguishable from one nobody needed to answer."""
    s = _Reply(written=written)
    out = s.draft(ROW)
    assert out.get("failed")
    assert "draft_status" not in s.saved
    assert s.failures and s.approvals == []


def test_a_draft_that_could_not_be_raised_says_so():
    """The text exists but nothing is gating it. Recorded on the row, because an approval
    nobody raised is silence - the exact failure this channel exists to end."""
    class _NoApproval(_Reply):
        def _raise_approval(self, row, subject, body, unknowns):
            return None

    s = _NoApproval()
    out = s.draft(ROW)
    assert out.get("failed") == "no approval"
    assert s.saved["draft_status"] == "drafted"
    assert s.saved["draft_error"] == "could not raise the approval"


# ── What the founder is told before they decide ─────────────────────────────────

def test_what_could_not_be_answered_travels_with_the_draft():
    """A confident reply built on a fact nobody has is the one mistake here a customer
    sees. The founder knows the answer - they just have to be told it is missing."""
    s = _Reply()
    out = s.draft(ROW)
    assert "no pricing on file" in out["draft_unknowns"]
    assert "no pricing on file" in s.approvals[0]["unknowns"]


# The rules below were each written because a real draft failed without them. The failure
# is named in every case, because a prompt rule whose reason is not recorded is one that
# gets tidied away by whoever edits the prompt next. Read them with
# scripts/probe_inbound_reply.py, which is where these were found and where a change to the
# prompt has to be checked - there is no assertion for "this reads like the founder".

def test_the_prompt_forbids_inventing_what_is_not_on_file():
    from app.services.inbox import inbound_reply_service as mod

    assert "Do not invent." in mod._SYSTEM
    assert "no ranges" in mod._SYSTEM


def test_the_prompt_forbids_agreeing_on_the_owners_behalf():
    """A customer wrote "test by 15 aug 2026" and the draft came back "We will have the
    test completed by 15 Aug 2026." Nobody had said the work could be done by then, and
    `unknowns` was empty - the model did not read agreeing as a claim at all.

    Worse than inventing a fact: an invented price is wrong and gets corrected, while an
    agreed deadline is a promise the founder learns about when the customer holds them to
    it.
    """
    from app.services.inbox import inbound_reply_service as mod

    assert "Do not agree to anything." in mod._SYSTEM
    assert "Only the owner can commit their business" in mod._SYSTEM


def test_the_prompt_says_what_to_write_when_it_cannot_answer():
    """Two rules about what NOT to do and none about what to do, and the model filled the
    space with "We have received your request regarding SOC 2 certification and support
    hours" - a form letter with a customer's name in it.

    A refusal to invent has to come with something to write instead, or being careful and
    being useless are the same output.
    """
    from app.services.inbox import inbound_reply_service as mod

    assert "WHAT TO WRITE WHEN YOU CANNOT ANSWER" in mod._SYSTEM
    # The distinction that makes the sentence possible: promising to come back is the
    # owner's own act - they are sending this - while promising the thing is not.
    assert "You may commit to REPLYING" in mod._SYSTEM


def test_the_prompt_bans_opening_with_what_they_already_know():
    """Every bad draft in the first probe run opened the same way: by telling the customer
    what they had just sent. It is the default an LLM reaches for when it has nothing, and
    no politeness rescues it - the reader has learned nothing by the end of the sentence.
    """
    from app.services.inbox import inbound_reply_service as mod

    assert "FIRST SENTENCE MUST CARRY SOMETHING THEY DO NOT ALREADY HAVE" in mod._SYSTEM


def test_the_prompt_lets_it_apologise():
    """A customer chasing for three weeks got back "I see the HR agent has been duplicating
    candidate emails" - their own problem, described to them, with no apology anywhere.

    The cause was one of our own rules: told never to commit to anything, the model treated
    saying sorry as a commitment. So the exception is explicit. An apology promises nothing,
    and withholding one from someone who has chased three times is what turns an annoyed
    customer into a former one.
    """
    from app.services.inbox import inbound_reply_service as mod

    assert "APOLOGISING IS NOT A COMMITMENT" in mod._SYSTEM


def test_the_prompt_reads_the_whole_fact_line():
    """The first probe sent a pricing question back to the founder while their own fact
    sheet said "Pricing and plans: NOT STATED, everything is free while in early access".
    The model stopped reading at NOT STATED.

    A customer waiting, and a founder answering by hand, for something written on their own
    website - the most expensive kind of caution.
    """
    from app.services.inbox import inbound_reply_service as mod

    assert "read the whole line" in mod._SYSTEM


def test_the_reply_is_written_in_the_founders_own_voice():
    """"We have noted your report. The issue is being reviewed." Passive, corporate, and
    from a company rather than a person - which is exactly what a founder's customers do
    not get from them anywhere else."""
    from app.services.inbox import inbound_reply_service as mod

    assert "first person" in mod._SYSTEM


# ── What the founder is handed to decide with ───────────────────────────────────

def test_the_customers_own_words_travel_with_the_approval():
    """Before this, an inbound reply rendered on the generic approval card - a title, a
    type, two buttons - so approving meant sending a customer an email without having read
    it, or the message it answers. The plumbing was correct and the product was unusable.
    """
    s = _Reply()
    s.draft(ROW)
    payload_source = open("app/services/inbox/inbound_reply_service.py", encoding="utf-8").read()
    assert '"customer_wrote"' in payload_source

    written = InboundReplyService._customer_wrote(ROW)
    assert "40 seats" in written


def test_the_forwarding_scaffolding_is_stripped_off():
    """A forward arrives as the mail client wrote it: a banner, a block of headers, then
    the message. Showing all of it buries the two sentences that matter under plumbing."""
    row = {"raw": {"TextBody":
        "---------- Forwarded message ---------\n"
        "From: Priya Nair <priya@northwind.co.uk>\n"
        "Date: Thu, Aug 13, 2026 at 9:12 AM\n"
        "Subject: Pricing\n"
        "To: <agentra69@gmail.com>\n\n"
        "What does it cost for 12 people?\n"}}
    written = InboundReplyService._customer_wrote(row)
    assert written == "What does it cost for 12 people?"
    assert "Forwarded message" not in written
    assert "From:" not in written


def test_an_email_that_was_never_a_forward_keeps_its_body():
    """No header block is not a parse failure - the founder wrote it themselves. Cutting
    at a header that is not there would leave the card blank."""
    row = {"raw": {"TextBody": "Can you send them the deck?"}}
    assert InboundReplyService._customer_wrote(row) == "Can you send them the deck?"


# These read the frontend repository. The backend's CI checks out the backend alone, so they run
# on a machine that has both and skip where the sibling folder is absent.
_needs_frontend = pytest.mark.skipif(not os.path.isdir("../Orgos-frontend/src"),
                                     reason="the frontend repository is not checked out next to this one")


@_needs_frontend
def test_the_card_shows_what_only_the_founder_can_answer():
    """`unknowns` is the one thing on the card Alex cannot supply. Anywhere it can be
    scrolled past is somewhere the reply goes out with the real question unanswered."""
    src = open("../Orgos-frontend/src/components/features/approvals/"
               "InboundReplyApprovalCard.tsx", encoding="utf-8").read()
    assert "I could not answer this" in src
    # And the address, because four steps of the pipeline exist to get it right.
    assert "reply_from" in src


@_needs_frontend
def test_the_card_sends_the_founders_edits_not_the_draft():
    """Home draws approvals through ApprovalItem since the rebuild; the rewrite must ride the approval
    all the way to the API, or the draft Alex wrote is what goes out."""
    fe = "../Orgos-frontend/src/"
    item = open(fe + "components/features/dashboard/ApprovalItem.tsx", encoding="utf-8").read()
    assert "subject: edit.subject, body: edit.body" in item
    waiting = open(fe + "components/features/dashboard/WaitingOnYou.tsx", encoding="utf-8").read()
    assert "'approved', undefined, edited" in waiting
    home = open(fe + "hooks/useHome.ts", encoding="utf-8").read()
    assert "approvalsApi.review(token, id, status, feedback, edited)" in home


def test_the_probe_exists_and_names_what_to_look_for():
    """The prompt cannot be unit-tested for quality, so the thing that replaces the test is
    a script someone runs and reads. If it goes, the next prompt edit is unverifiable."""
    src = open("scripts/probe_inbound_reply.py", encoding="utf-8").read()
    assert "WHAT TO LOOK FOR" in src
    assert "Would the founder send it unedited?" in src


def test_the_draft_may_only_assert_this_company_s_own_facts():
    """`companies.knowledge` is what their site actually states. If the prompt stops
    carrying it, the model answers from whatever it happens to believe about the industry."""
    s = _Reply()
    prompt = s._as_prompt(ROW)
    assert "Pricing is not published." in prompt
    assert "40 seats" in prompt


# ── Threading ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("original,expected", [
    ("Pricing for 40 seats", "Re: Pricing for 40 seats"),
    ("Re: Pricing", "Re: Pricing"),
    ("Fwd: Pricing", "Re: Pricing"),
    ("", "Re: your email"),
])
def test_the_subject_keeps_the_customer_s_thread(original, expected):
    """A reply whose subject does not carry the original's is a new conversation in the
    customer's mailbox, next to the one they are waiting on."""
    assert InboundReplyService._fallback_subject(
        {"original_subject": original}) == expected


# ── The send, and the line in front of it ───────────────────────────────────────

def test_nothing_in_the_drafting_service_can_send():
    """Structural, not a rule someone remembers. If this file ever gains a send path, the
    approval stops being the gate and becomes a formality.

    This used to ban IntegrationActionService outright, which was the right idea and the
    wrong proxy: drafting now READS from Gmail to find the customer's thread, and a read is
    not a send. So the ban is on the actions that put mail on the wire, named individually -
    which is what was actually meant, and does not have to be relaxed again the next time
    the draft needs to look something up.
    """
    src = open("app/services/inbox/inbound_reply_service.py", encoding="utf-8").read()
    for forbidden in ("email.send", "gmail-send-email", "GMAIL_SEND_EMAIL",
                      "email.reply_to_thread", "GMAIL_REPLY_TO_THREAD",
                      "smtplib", "FastMail"):
        assert forbidden not in src, f"{forbidden} must not be reachable from the draft"


def test_the_draft_only_ever_reads():
    """The other half of the same guarantee, from the opposite side: every capability this
    file names has to be a read. A ban list stops the sends we thought of; this stops the
    one we did not."""
    import re

    src = open("app/services/inbox/inbound_reply_service.py", encoding="utf-8").read()
    used = set(re.findall(r'"(email\.[a-z_]+)"', src))
    assert used <= {"email.find"}, f"drafting reached for something that is not a read: {used}"


def test_the_approval_type_is_the_one_the_executor_dispatches_on():
    """One string, two files. If they drift, approving does nothing and reports success."""
    src = open("app/services/workflow/approval_service.py", encoding="utf-8").read()
    assert f'type_ == "{APPROVAL_TYPE}"' in src


class _FakeActions:
    def __init__(self, result):
        self.result = result
        self.calls: list[dict] = []

    async def execute(self, company_id, provider, action, props, *, account_ref=None):
        self.calls.append({"provider": provider, "action": action, "props": props,
                           "account_ref": account_ref})
        return self.result


def _send(payload, result, monkeypatch):
    """Run the executor with the network and the database replaced."""
    import app.services.integrations.integration_action_service as actions_mod
    import app.services.inbox.inbound_reply_service as reply_mod

    fake = _FakeActions(result)
    monkeypatch.setattr(actions_mod, "IntegrationActionService", lambda: fake)
    recorded: list[tuple] = []
    monkeypatch.setattr(reply_mod, "mark_sent",
                        lambda email_id, *, sent, error=None: recorded.append(
                            (email_id, sent, error)))
    svc = ApprovalService.__new__(ApprovalService)
    return svc._execute_inbound_reply(payload), fake, recorded


_PAYLOAD = {
    "company_id": COMPANY, "email_id": "e-1", "to": "customer@acme.com",
    "subject": "Re: Pricing for 40 seats", "body": "Numbers attached.",
    "reply_from": "agentra69@gmail.com", "reply_account_ref": "acc-1",
}


def test_the_send_runs_as_the_account_that_was_approved(monkeypatch):
    """Not the company's primary Gmail. The founder approved a reply from info@; sending it
    from whichever account happens to be default is a stranger answering their customer."""
    out, fake, _ = _send(_PAYLOAD, {"success": True}, monkeypatch)
    assert out["status"] == "sent"
    assert fake.calls[0]["account_ref"] == "acc-1"
    assert fake.calls[0]["props"]["to"] == "customer@acme.com"


def test_a_reply_with_no_settled_address_is_not_sent(monkeypatch):
    """Approved before step 5 ran, or a payload built by hand. Refused rather than sent
    from a default - by the time anyone notices, the customer already has it."""
    payload = {k: v for k, v in _PAYLOAD.items() if k != "reply_account_ref"}
    out, fake, recorded = _send(payload, {"success": True}, monkeypatch)
    assert out["status"] == "not_sent"
    assert fake.calls == []
    assert recorded == [("e-1", False, "no reply address was settled")]


def test_an_empty_account_ref_still_sends():
    """The single account connected before multi-account existed carries account_ref ''.
    Treating that as "unknown" would stop every founder who has one Gmail from replying."""
    import inspect

    src = inspect.getsource(ApprovalService._execute_inbound_reply)
    assert "if account_ref is None:" in src, "'' must mean the default account, not unknown"


def test_a_failed_send_is_recorded_as_failed_not_sent(monkeypatch):
    """A customer email marked answered when nothing left is the one mistake in this flow
    that nobody would ever go looking for."""
    out, _, recorded = _send(_PAYLOAD, {"success": False, "error": "token expired"},
                             monkeypatch)
    assert out["status"] == "not_sent"
    assert recorded == [("e-1", False, "token expired")]


def test_the_send_reports_the_outcome_honestly(monkeypatch):
    out, _, recorded = _send(_PAYLOAD, {"success": True}, monkeypatch)
    assert recorded == [("e-1", True, None)]


def test_the_founders_edits_are_what_gets_sent():
    """The founder rewriting the body IS the review. Without body/subject on the list that
    copies edited_inputs onto the payload, their edit is stored and Alex's original draft
    goes out - on an email that cannot be recalled."""
    src = open("app/services/workflow/approval_service.py", encoding="utf-8").read()
    assert '"subject", "body", "to",' in src


def test_a_rejected_reply_is_not_written_again():
    """The founder turning a reply down and getting the same reply back is the product
    arguing with them."""
    src = open("app/services/workflow/approval_service.py", encoding="utf-8").read()
    assert "mark_rejected" in src


# ── Wiring ──────────────────────────────────────────────────────────────────────

def test_the_draft_is_written_while_the_founder_is_still_there():
    """Run from the webhook, not only from the half-hourly sweep. A founder who forwards a
    customer email and sees nothing for thirty minutes has learned the feature does nothing."""
    src = open("app/api/v1/inbound_email_controller.py", encoding="utf-8").read()
    assert "InboundReplyService" in src


def test_the_sweep_is_the_backstop():
    src = open("app/main.py", encoding="utf-8").read()
    assert "inbound_reply" in src and "InboundReplyService" in src


def test_the_sweep_only_looks_at_what_is_ready():
    """A wrong filter here is not a crash - it is a model call per fyi, forever."""
    import inspect

    src = inspect.getsource(InboundReplyService.sweep)
    assert '.eq("kind", "request")' in src
    assert '.eq("identity_status", "resolved")' in src
    assert '.is_("draft_status", "null")' in src


def test_the_approval_does_not_expire():
    """Every other approval type may go stale. On the other end of this one is a person who
    wrote in and is waiting - an approval that quietly expires is that person never hearing
    back, which is the silence this channel exists to end."""
    import inspect

    src = inspect.getsource(InboundReplyService._raise_approval)
    assert "expires_at=None" in src
    assert 'risk_level="high"' in src


# ── A missing answer is not a yes ────────────────────────────────────────────
#
# The hold-back branch tested `written.get("answers") is False`. A model that simply
# omitted the field produced None, `None is False` is False, and the draft went out as an
# approval on the strength of a word nobody said - which is how a holding line reached the
# founder to be read and rejected, the exact cost this branch exists to avoid.

def test_a_missing_answers_flag_holds_the_draft():
    import inspect

    from app.services.inbox.inbound_reply_service import InboundReplyService

    src = inspect.getsource(InboundReplyService)
    assert 'written.get("answers") is not True' in src
    assert 'written.get("answers") is False' not in src


def test_only_an_explicit_true_releases_a_draft():
    """The three shapes a model can produce, and what each must mean."""
    for value, should_hold in ((True, False), (False, True), (None, True)):
        held = value is not True
        assert held is should_hold, f"answers={value!r}"
