"""The free tier, and the two things it must never do.

Every rule here was chosen from a measurement over 296 real messages rather than from what
sounded reasonable, and the tests name the measurement - because a rule whose evidence is
not recorded is one the next person tidies away.
"""

from __future__ import annotations

import pytest

from app.services.inbox.inbox_filter_service import InboxFilter

FILTER = InboxFilter()


def row(*, sender="priya@northwind.co.uk", labels=(), bulk=()):
    return {"original_from": sender,
            "raw": {"labelIds": list(labels), "signals": {"bulk": list(bulk)}}}


def verdict(**kw):
    return FILTER.classify(row(**kw))["attention"]


def rule(verdict_="hold", by="model", sender="priya@northwind.co.uk"):
    return {sender: {"id": "r-1", "sender": sender, "verdict": verdict_,
                     "created_by": by, "reason": "because"}}


# ── The learned tier ────────────────────────────────────────────────────────────
#
# Where the work actually goes. Measured on a real business mailbox: 81 of the 87 weekly
# messages that survive the structural tier come from TWO addresses. Judging those again
# every week is paying repeatedly for an answer somebody already gave.

def test_a_learned_rule_settles_a_sender_without_a_model_call():
    out = FILTER.classify(row(), rules=rule("hold"))
    assert out["attention"] == "hold"
    assert out["attention_by"] == "learned"


def test_a_learned_rule_may_surface_as_well_as_hold():
    """The asymmetry the architecture turns on. Learning that something MATTERS is safe -
    a wrong surface costs one notification. Only learning to make things disappear is
    dangerous, and that is what is forbidden."""
    assert FILTER.classify(row(), rules=rule("surface"))["attention"] == "surface"


def test_nothing_learned_can_ever_drop():
    """The rule the whole design rests on, checked at the one place that could break it.

    A wrong hold leaves the message readable, so the mistake can be found. A wrong drop is
    invisible AND self-confirming - once something stops being shown it can never be
    discovered to have mattered, so the error can never be proven wrong. A system that can
    learn its way to drop goes blind while reporting success.
    """
    for bad in ("drop", "delete", "ignore", ""):
        out = FILTER.classify(row(), rules=rule(bad))
        assert out["attention"] != "drop"


def test_the_founders_own_rule_beats_the_structural_drop():
    """An explicit preference still beats disposable-category evidence."""
    out = FILTER.classify(
        row(labels=["CATEGORY_PROMOTIONS"], bulk=["list-unsubscribe"]),
        rules=rule("surface", by="founder"))
    assert out["attention"] == "surface"
    assert out["attention_by"] == "founder"


def test_a_model_rule_does_not_beat_the_structural_drop():
    """The other half. Only a person's explicit instruction outranks the evidence; a rule
    the model proposed has to live below it, because it is the one that might be wrong in
    a way nobody has checked yet."""
    out = FILTER.classify(
        row(labels=["CATEGORY_PROMOTIONS"], bulk=["list-unsubscribe"]),
        rules=rule("surface", by="model"))
    assert out["attention"] == "drop"


def test_a_rule_for_a_different_sender_does_nothing():
    assert FILTER.classify(row(), rules=rule(sender="someone-else@x.com"))["attention"] \
        == "review"


def test_an_applied_rule_is_reported_so_it_can_be_stamped():
    """A rule nobody has used in months is one whose sender has gone quiet or whose reason
    has gone stale, and both are worth seeing before trusting it."""
    assert FILTER.classify(row(), rules=rule("hold"))["_rule_id"] == "r-1"


# ── What may be dropped ─────────────────────────────────────────────────────────

def test_both_signals_agreeing_is_a_drop():
    """A disposable category plus sender-declared bulk evidence is enough."""
    assert verdict(labels=["CATEGORY_PROMOTIONS"], bulk=["list-unsubscribe"]) == "drop"


def test_updates_plus_bulk_is_reviewed_not_dropped():
    """Live counterexample to the old two-signal rule.

    Render memory-limit alerts, Supabase security warnings and Gmail storage warnings all
    arrived in CATEGORY_UPDATES carrying bulk headers. Updates describes transactional
    mail, not disposable mail, so the content judge has to read it.
    """
    assert verdict(labels=["CATEGORY_UPDATES"], bulk=["feedback-id"]) == "review"


def test_the_update_review_reason_does_not_claim_it_was_in_primary():
    out = FILTER.classify(row(labels=["CATEGORY_UPDATES"], bulk=["feedback-id"]))
    assert "Primary" not in out["attention_reason"]
    assert "no disposable mail category agreed" in out["attention_reason"]


def test_our_own_mail_is_dropped_on_one_signal():
    """The single exception, and structural rather than statistical: no customer is waiting
    at the other end of an email this account sent itself. 17 of the 30 that reached Gmail's
    Primary tab were this product's own digests."""
    assert FILTER.classify(row(sender="me@zavorik.com"),
                           own_addresses={"me@zavorik.com"})["attention"] == "drop"


# ── What may not ────────────────────────────────────────────────────────────────

def test_bulk_headers_alone_are_not_a_drop():
    """The finding that changed the design. Taken alone these would have dropped a Render
    alert about this product's own backend, a Tally data-breach notice, and four login OTPs
    - all machine-sent, all carrying bulk headers because they leave through the same
    infrastructure marketing does, all worth showing a founder.

    Machine-sent and unwanted are different questions, and a deploy failure lives in the gap.
    """
    assert verdict(bulk=["feedback-id"]) == "review"
    assert verdict(bulk=["list-unsubscribe", "list-id", "precedence"]) == "review"


def test_gmails_tabs_alone_are_not_a_drop():
    """Tabs are a personal-Gmail feature and are frequently off on the Workspace accounts
    this is for. A tier that leans on them alone is a tier that vanishes on a business
    mailbox - the exact mailbox where a missed customer email costs something."""
    assert verdict(labels=["CATEGORY_UPDATES"]) == "review"


def test_an_unknown_sender_is_never_dropped():
    """The most tempting rule available and the most dangerous. A customer writing for the
    first time is an unknown sender BY DEFINITION, so a filter that drops on "not in
    contacts" discards precisely the person this feature exists to catch.

    Evidence a sender supplied about itself may be dropped on. Not knowing something may
    not.
    """
    assert verdict(sender="someone-we-have-never-heard-of@example.com") == "review"


def test_nothing_here_ever_says_surface_or_hold():
    """Both are judgements about whether a person cares, and nothing in this file knows
    that. A free tier that starts claiming them is a free tier quietly making the
    decisions."""
    for case in (row(), row(labels=["CATEGORY_UPDATES"]), row(bulk=["list-id"]),
                 row(labels=["SPAM"], bulk=["list-id"])):
        assert FILTER.classify(case)["attention"] in ("drop", "review")


def test_no_verdict_is_reached_by_a_vocabulary():
    """No banned-words list, no "sounds like marketing". Those go stale the week they are
    written and a sender routes around them without changing anything that matters."""
    src = open("app/services/inbox/inbox_filter_service.py", encoding="utf-8").read()
    for word in ("unsubscribe now", "sale", "offer", "newsletter", "webinar", "discount"):
        assert word not in src.lower(), f"a vocabulary crept in: {word!r}"


# ── Every verdict has to be answerable later ────────────────────────────────────

@pytest.mark.parametrize("kw", [
    {"labels": ["CATEGORY_PROMOTIONS"], "bulk": ["list-unsubscribe"]},
    {"bulk": ["feedback-id"]},
    {"labels": ["CATEGORY_UPDATES"]},
    {},
])
def test_the_reason_is_recorded_in_words(kw):
    """"Why did I never see this?" has to have an answer eighteen months later, from the
    row, without re-running a classifier that has since changed its mind."""
    out = FILTER.classify(row(**kw))
    assert out["attention_reason"]
    assert out["attention_by"] == "structural"


def test_the_sweep_only_touches_mailbox_mail():
    """Forwarded email has its own pipeline and its own meaning of noise. Pointing this at
    it would re-decide something a human already decided by forwarding."""
    import inspect

    src = inspect.getsource(InboxFilter.sweep)
    assert '.eq("source", "inbox")' in src


def test_the_accounts_own_addresses_come_from_gmail():
    """Not a hardcoded list and not a guess - the send-as list Gmail itself returns, which
    ReplyIdentityService already records."""
    import inspect

    src = inspect.getsource(InboxFilter._own_addresses)
    assert "primary_address" in src and "addresses" in src
