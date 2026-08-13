"""The reply, and the line between writing one and sending one.

Steps 1-5 end with an email that is understood. This is the step a customer sees, and the
only one that cannot be taken back - so the tests here are mostly about what does NOT
happen: what is not drafted, what is not sent, and what is not recorded as sent.

The single most important property is structural rather than behavioural: nothing in the
drafting service can put an email on the wire. The send lives behind an approval, and the
only way to reach it is for a person to approve.
"""

from __future__ import annotations

import pytest

from app.services.approval_service import ApprovalService
from app.services.inbound_reply_service import APPROVAL_TYPE, InboundReplyService

COMPANY = "co-1"
ROW = {
    "id": "e-1", "company_id": COMPANY,
    "kind": "request", "identity_status": "resolved",
    "original_from": "customer@acme.com", "original_to": "info@zavorik.com",
    "original_subject": "Pricing for 40 seats",
    "reply_from": "info@zavorik.com", "reply_account_ref": "acc-1",
    "asks_for": "a price for 40 seats", "deadline": "by Friday",
    "raw": {"TextBody": "Hi - what would 40 seats cost us? Need to know by Friday."},
}


class _Reply(InboundReplyService):
    """The model call, the write and the approval, stubbed."""

    #: Distinct from None, which is what a failed model call actually returns.
    _DEFAULT = object()

    def __init__(self, *, written=_DEFAULT, facts="Zavorik\nPricing is not published."):
        self._written = {
            "subject": "Re: Pricing for 40 seats",
            "body": "Happy to help - sending numbers across today.",
            "unknowns": "their price for 40 seats - no pricing on file",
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


def test_the_prompt_forbids_inventing_what_is_not_on_file():
    from app.services import inbound_reply_service as mod

    assert "must NOT answer it" in mod._SYSTEM
    assert "do not offer a range" in mod._SYSTEM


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
    approval stops being the gate and becomes a formality."""
    src = open("app/services/inbound_reply_service.py", encoding="utf-8").read()
    for forbidden in ("IntegrationActionService", "send-email", "smtplib", "FastMail"):
        assert forbidden not in src, f"{forbidden} must not be reachable from the draft"


def test_the_approval_type_is_the_one_the_executor_dispatches_on():
    """One string, two files. If they drift, approving does nothing and reports success."""
    src = open("app/services/approval_service.py", encoding="utf-8").read()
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
    import app.services.integration_action_service as actions_mod
    import app.services.inbound_reply_service as reply_mod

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
    "reply_from": "info@zavorik.com", "reply_account_ref": "acc-1",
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
    src = open("app/services/approval_service.py", encoding="utf-8").read()
    assert '"subject", "body", "to",' in src


def test_a_rejected_reply_is_not_written_again():
    """The founder turning a reply down and getting the same reply back is the product
    arguing with them."""
    src = open("app/services/approval_service.py", encoding="utf-8").read()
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
