"""Offer letters.

One rule dominates: a number nobody supplied is never written. An offer letter is the one
artefact a candidate reads as a promise, so most of these tests do nothing but check that
a blank stayed blank - in the stored terms, in the rendered letter, and in the refusal to
send a letter that still has gaps.

The rest cover the two gates: the owner's hire approval, and versioning, because a
candidate who has already read v1 must not have it silently rewritten under them.
"""

import re
import types

import pytest

from app.services.hiring import offer_service as os_mod
from app.services.hiring.offer_service import OfferService

def _visible_text(html: str) -> str:
    """What a reader sees - markup and inline CSS stripped, so assertions are about the
    letter rather than about hex colours that happen to contain digits."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


CAND = {"id": "cand1", "company_id": "c1", "requisition_id": "r1", "name": "Alex Doe"}
FULL_TERMS = {"start_date": "2026-09-01", "salary_amount": 2500000,
              "salary_currency": "INR", "salary_period": "year", "location": "Bengaluru"}


def _svc(*, candidate=CAND, requisition=None, offers=None, approval_status="approved"):
    offers = list(offers or [])
    patched = []

    def create_offer(data):
        row = {"id": f"off{len(offers) + 1}", "status": "draft", **data}
        offers.append(row)
        return row

    def patch(offer_id, data):
        row = next(o for o in offers if o["id"] == offer_id)
        row.update(data)
        patched.append((offer_id, data))
        return row

    svc = OfferService.__new__(OfferService)
    svc._offers = types.SimpleNamespace(
        create_offer=create_offer,
        list_for_candidate=lambda cid: sorted(
            [o for o in offers if o["candidate_id"] == cid],
            key=lambda o: o.get("version") or 0, reverse=True),
        get_by_id=lambda oid: next((o for o in offers if o["id"] == oid), None),
        patch=patch,
    )
    svc._cands = types.SimpleNamespace(
        get_by_id=lambda cid: candidate,
        patch=lambda cid, data: patched.append((cid, data)),
    )
    svc._reqs = types.SimpleNamespace(
        get_by_id=lambda rid: requisition if requisition is not None
        else {"id": "r1", "company_id": "c1", "title": "Backend Engineer",
              "approval_id": "appr1" if approval_status else None},
    )
    svc._companies = types.SimpleNamespace(find_one=lambda **kw: {"id": "c1", "name": "Acme Inc"})
    svc._approval_status = approval_status
    return svc, offers, patched


@pytest.fixture(autouse=True)
def approval_lookup(monkeypatch):
    """Stub the approvals table read so the gate can be driven from the test."""
    holder = {}

    class _Q:
        def select(self, *a): return self
        def eq(self, *a): return self
        def maybe_single(self): return self
        def execute(self): return types.SimpleNamespace(data={"status": holder.get("status")})

    monkeypatch.setattr(os_mod, "supabase", types.SimpleNamespace(table=lambda name: _Q()))
    return holder


# ── Nothing is invented ──────────────────────────────────────────────────────

def test_a_missing_salary_is_named_not_filled_in():
    svc, _, _ = _svc()
    out = svc.draft_offer("c1", "cand1", {"start_date": "2026-09-01", "location": "Remote"})

    assert out["ready_to_send"] is False
    assert "salary amount" in out["missing_fields"]
    # The letter shows a gap to fill, never a plausible figure.
    assert "to be filled: salary amount" in out["offer"]["body_html"]
    assert "salary_amount" not in out["offer"]["terms"]


def test_a_complete_offer_has_nothing_missing():
    svc, _, _ = _svc()
    out = svc.draft_offer("c1", "cand1", FULL_TERMS)

    assert out["ready_to_send"] is True and out["missing_fields"] == []
    assert "to be filled" not in out["offer"]["body_html"]
    assert "2,500,000" in out["offer"]["body_html"]


def test_an_unparseable_salary_becomes_missing_rather_than_zero():
    svc, _, _ = _svc()
    out = svc.draft_offer("c1", "cand1", {**FULL_TERMS, "salary_amount": "competitive"})

    assert "salary amount" in out["missing_fields"]
    assert "salary_amount" not in out["offer"]["terms"]
    # The failure mode that matters, checked on what a reader actually sees rather than
    # on the markup: no figure at all, and the word they typed does not survive as if it
    # were one.
    visible = _visible_text(out["offer"]["body_html"])
    assert "to be filled: salary amount" in visible
    assert "competitive" not in visible.lower()
    # Dates and other supplied terms still print - it is specifically the compensation
    # that has no figure, because none was given.
    assert "2026-09-01" in visible


def test_terms_nobody_supplied_are_absent_not_defaulted():
    svc, _, _ = _svc()
    terms = svc.draft_offer("c1", "cand1", FULL_TERMS)["offer"]["terms"]

    for never_assumed in ("equity", "bonus", "reporting_to", "expires_on"):
        assert never_assumed not in terms


def test_the_role_title_falls_back_to_the_requisition_not_to_a_guess():
    svc, _, _ = _svc()
    terms = svc.draft_offer("c1", "cand1", FULL_TERMS)["offer"]["terms"]
    assert terms["title"] == "Backend Engineer"


def test_the_letter_escapes_what_a_human_typed():
    svc, _, _ = _svc()
    out = svc.draft_offer("c1", "cand1", {**FULL_TERMS, "location": "<script>alert(1)</script>"})
    assert "<script>" not in out["offer"]["body_html"]
    assert "&lt;script&gt;" in out["offer"]["body_html"]


# ── Sending is gated ─────────────────────────────────────────────────────────

def test_a_letter_with_gaps_cannot_be_sent(approval_lookup):
    approval_lookup["status"] = "approved"
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", {"location": "Remote"})

    out = svc.mark_sent("c1", offers[0]["id"])
    assert "before sending" in out["error"]
    assert offers[0]["status"] == "draft"


def test_an_unapproved_hire_cannot_have_its_offer_sent(approval_lookup):
    approval_lookup["status"] = "pending"
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)

    out = svc.mark_sent("c1", offers[0]["id"])
    assert "not approved yet" in out["error"]
    assert offers[0]["status"] == "draft"


def test_an_approved_complete_offer_can_be_sent(approval_lookup):
    approval_lookup["status"] = "approved"
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)

    out = svc.mark_sent("c1", offers[0]["id"])
    assert out["sent"] is True and offers[0]["status"] == "sent"
    # Marked as sent, not emailed - this system does not write to candidates on its own.
    assert "nothing was emailed by this system" in out["next"]


def test_an_offer_with_no_approval_on_record_cannot_be_sent(approval_lookup):
    approval_lookup["status"] = "approved"
    svc, offers, _ = _svc(requisition={"id": "r1", "company_id": "c1", "title": "X",
                                       "approval_id": None})
    svc.draft_offer("c1", "cand1", FULL_TERMS)

    out = svc.mark_sent("c1", offers[0]["id"])
    assert "no hire approval on record" in out["error"]


def test_the_same_offer_cannot_be_sent_twice(approval_lookup):
    approval_lookup["status"] = "approved"
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)
    svc.mark_sent("c1", offers[0]["id"])

    assert "already sent" in svc.mark_sent("c1", offers[0]["id"])["error"]


# ── Versions and answers ─────────────────────────────────────────────────────

def test_a_renegotiated_offer_is_a_new_version_not_an_edit():
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)
    svc.draft_offer("c1", "cand1", {**FULL_TERMS, "salary_amount": 2800000})

    assert [o["version"] for o in offers] == [1, 2]
    # What the candidate read the first time is still on record, unchanged.
    assert offers[0]["terms"]["salary_amount"] == 2500000
    assert "version 2" in offers[1]["body_html"]


def test_accepting_records_the_answer(approval_lookup):
    approval_lookup["status"] = "approved"
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)
    svc.mark_sent("c1", offers[0]["id"])

    out = svc.record_response("c1", offers[0]["id"], accepted=True)
    assert out["recorded"] is True and offers[0]["status"] == "accepted"


def test_declining_closes_the_candidate_with_the_reason(approval_lookup):
    approval_lookup["status"] = "approved"
    svc, offers, patched = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)
    svc.mark_sent("c1", offers[0]["id"])

    svc.record_response("c1", offers[0]["id"], accepted=False, note="took another role")
    assert offers[0]["status"] == "declined"
    candidate_patch = next(p for p in patched if p[0] == "cand1")[1]
    assert candidate_patch["stage"] == "rejected"
    assert "took another role" in candidate_patch["reject_reason"]


def test_an_unsent_offer_cannot_be_answered():
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)
    assert "only a sent offer" in svc.record_response("c1", offers[0]["id"], accepted=True)["error"]


def test_an_answered_offer_cannot_be_withdrawn(approval_lookup):
    approval_lookup["status"] = "approved"
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)
    svc.mark_sent("c1", offers[0]["id"])
    svc.record_response("c1", offers[0]["id"], accepted=True)

    assert "already accepted" in svc.withdraw("c1", offers[0]["id"])["error"]


# ── Scoping ──────────────────────────────────────────────────────────────────

def test_another_companys_candidate_gets_no_offer():
    svc, offers, _ = _svc(candidate={"id": "cand1", "company_id": "c2"})
    assert svc.draft_offer("c1", "cand1", FULL_TERMS)["error"] == "candidate not found"
    assert offers == []


def test_another_companys_offer_is_not_readable():
    svc, offers, _ = _svc()
    svc.draft_offer("c1", "cand1", FULL_TERMS)
    assert svc.get_offer("c2", offers[0]["id"]) is None
    assert "not found" in svc.mark_sent("c2", offers[0]["id"])["error"]
