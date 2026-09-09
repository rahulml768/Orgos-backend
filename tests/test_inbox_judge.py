"""The tier that reads the words - and the two things it is not allowed to do.

Six messages a week reach here on a real business mailbox: everything else was settled by
evidence, for free. That changes what this is optimised for. It is not a throughput problem
and not a cost problem - it is the last thing standing between a message and a founder never
seeing it, so the tests are about what it must never quieten.
"""

from __future__ import annotations

import pytest

from app.services.inbox.inbox_judge_service import BATCH, RULE_EVIDENCE, InboxJudge

JUDGE = InboxJudge()


def verdict(v):
    return JUDGE._verdict(v)


# ── What it may return ──────────────────────────────────────────────────────────

def test_a_model_can_never_drop():
    """Not reachable from here at all. A model does not get to make something unfindable
    on the strength of one reading of one email."""
    for bad in ("drop", "delete", "bin", "ignore", "", None, "SURFACE!!"):
        assert verdict({"verdict": bad})["attention"] in ("surface", "hold")


def test_anything_unrecognised_surfaces_rather_than_quietens():
    """The direction an unknown answer has to fail in. A model returning something
    unexpected is not evidence that a message needs nothing."""
    assert verdict({"verdict": "maybe"})["attention"] == "surface"
    assert verdict({})["attention"] == "surface"


def test_the_reason_is_kept():
    out = verdict({"verdict": "hold", "reason": "a task was closed in Basecamp"})
    assert out["attention_reason"] == "a task was closed in Basecamp"
    assert out["attention_by"] == "model"


# ── The question it is asked ────────────────────────────────────────────────────

def test_it_is_not_asked_to_rank_importance():
    """Important is subjective and varies per founder; a model asked it will invent a
    hierarchy for somebody else's business and be wrong invisibly. The question that
    generalises is whether anything is being ASKED of them."""
    from app.services.inbox import inbox_judge_service as mod

    assert "Do NOT rank by importance" in mod._SYSTEM
    assert "it needs them to do or decide something" in mod._SYSTEM


def test_it_is_asked_who_the_request_is_waiting_on_not_just_whether_one_exists():
    """The question that decides most project mail.

    This mailbox is subscribed to threads its owner is a MEMBER of, so a large part of what
    arrives is two other people talking. "Is somebody asking something" is answered YES by
    all of it - measured, that surfaced fifteen Basecamp messages where a client was asking
    a question of the colleague who serves them, and the owner was only watching. Real
    question, real person waiting, wrong reader."""
    from app.services.inbox import inbox_judge_service as mod

    assert "BUT WAITING ON WHOM" in mod._SYSTEM
    # And the safeguard survives the sharper question: unaddressed mail stays theirs.
    assert "could be meant for anyone on the thread, treat it as" in mod._SYSTEM


def test_the_model_is_told_whose_mailbox_it_is_reading():
    """Without it, "asked of whom" is unanswerable and the model can only fall back to
    "is anything being asked" - which is the failure above. Read per row rather than per
    batch because two mailboxes are connected and a batch can span both."""
    from app.services.inbox.inbox_judge_service import InboxJudge

    out = InboxJudge._as_prompt([
        {"id": "e-1", "forwarded_by": "rahul.mittal@nucleoanalytics.com",
         "original_from": "notifications@app.basecamp.com", "subject": "Re: Web Dev",
         "raw": {"TextBody": "which flow did you want?"}},
        {"id": "e-2", "forwarded_by": "other@example.com",
         "original_from": "a@b.com", "subject": "hi", "raw": {"TextBody": "hello"}},
    ])
    assert "mailbox of: rahul.mittal@nucleoanalytics.com" in out
    assert "mailbox of: other@example.com" in out


def test_html_only_mail_is_read_as_words_not_stylesheet():
    """The connected mailbox stores many HTML-only messages in TextBody.

    Reading the first 1,200 raw characters gave the judge CSS instead of the account alert
    below it, so an actionable holdings warning was confidently held.
    """
    out = InboxJudge._as_prompt([{
        "id": "e-html", "original_to": "owner@example.com",
        "original_from": "alerts@example.com", "subject": "Account warning",
        "raw": {"TextBody": (
            "<!doctype html><html><head><style>.button{color:red}</style></head>"
            "<body><p>Your account becomes inactive tomorrow.</p></body></html>"
        )},
    }])
    assert "Your account becomes inactive tomorrow." in out
    assert "<!doctype" not in out.lower()
    assert ".button" not in out


def test_it_is_told_not_to_name_a_relationship_it_cannot_see():
    """A reason may say what somebody asked; it may not say what they ARE to this business.

    This mailbox receives project mail because its owner is a MEMBER of the thread, so the
    person writing is as likely to be a colleague, a contractor or a supplier as a customer,
    and one message does not say which. Measured: reasons came back reading "client asks for
    confirmation" for threads whose other end was a teammate - a fact nobody established,
    put in front of the founder in the digest, where it reads as though we knew."""
    from app.services.inbox import inbox_judge_service as mod

    assert "DO NOT NAME A RELATIONSHIP YOU CANNOT SEE" in mod._SYSTEM
    # And the prompt must not hand it the word back as a worked example, which is where the
    # habit came from in the first place.
    assert "'the client'" not in mod._SYSTEM.replace(
        "Calling one of them 'the client'", "")


def test_hold_is_defined_as_nothing_to_do_not_as_unimportant():
    """Otherwise a signed contract or a payment landing gets held for being calm - and
    those are exactly what a founder wants to see even with nothing to do about them."""
    from app.services.inbox import inbox_judge_service as mod

    assert "HOLD IS NOT 'UNIMPORTANT'" in mod._SYSTEM


def test_uncertainty_surfaces():
    """The two mistakes are not equal, and the prompt has to say so: a wrongly surfaced
    message costs seconds, a wrongly held one costs a customer or an outage."""
    from app.services.inbox import inbox_judge_service as mod

    assert "WHEN YOU CANNOT TELL, SURFACE IT" in mod._SYSTEM


def test_machine_sent_is_not_the_question():
    """Measured: a Render alert about this product's own backend, a breach notice and four
    OTPs were all machine-sent and all worth showing."""
    from app.services.inbox import inbox_judge_service as mod

    assert "being machine-sent has nothing to do with whether it matters" in mod._SYSTEM


def test_each_judgement_isolated_from_adjacent_mail():
    """A live provider preserved UUIDs but shifted reasons across an eight-message batch.

    The judge sees only a handful of unresolved messages each week; one call per message is
    the reliable boundary and prevents a loan offer inheriting a holdings-alert reason.
    """
    assert BATCH == 1


def test_a_person_writing_through_a_tool_is_still_a_person():
    """The case the business mailbox is full of - a client's comment arrives wrapped in a
    Basecamp notification, and the wrapper is not the message."""
    from app.services.inbox import inbox_judge_service as mod

    assert "the notification wrapper does not change that" in mod._SYSTEM


# ── Turning repetition into a rule ──────────────────────────────────────────────

class _Repo:
    def __init__(self, existing=None):
        self.existing = existing or {}
        self.taught: list[dict] = []

    def active_rules(self, company_id):
        return self.existing

    def teach(self, company_id, sender, verdict_, *, reason="", evidence_count=1,
              created_by="model"):
        self.taught.append({"sender": sender, "verdict": verdict_,
                            "evidence": evidence_count, "by": created_by})
        return self.taught[-1]


@pytest.fixture
def repo(monkeypatch):
    import app.repositories.inbox_rule_repository as mod

    r = _Repo()
    monkeypatch.setattr(mod, "InboxRuleRepository", lambda: r)
    return r


def _judged(sender, verdicts):
    return [({"original_from": sender}, {"attention": v}) for v in verdicts]


def test_a_sender_judged_the_same_way_enough_times_becomes_a_rule(repo):
    """Where the cost actually goes. On the measured mailbox, 81 of 87 weekly messages come
    from two addresses - re-judging those every week is paying repeatedly for an answer
    already given."""
    JUDGE._propose_rules("co-1", _judged("info@tool.com", ["hold"] * RULE_EVIDENCE))
    assert repo.taught[0]["sender"] == "info@tool.com"
    assert repo.taught[0]["verdict"] == "hold"
    assert repo.taught[0]["by"] == "model"


def test_one_message_is_not_a_pattern(repo):
    JUDGE._propose_rules("co-1", _judged("info@tool.com", ["hold"] * (RULE_EVIDENCE - 1)))
    assert repo.taught == []


def test_a_sender_that_sends_both_kinds_gets_no_rule(repo):
    """The project tool that carries both status noise AND a client's actual words. A rule
    there would be wrong half the time, and wrong in the direction that hides somebody
    talking to you."""
    JUDGE._propose_rules("co-1", _judged("notifications@basecamp.com",
                                         ["hold", "hold", "surface"]))
    assert repo.taught == []


def test_an_existing_rule_is_not_overwritten(repo):
    """Especially not the founder's. The model does not get to revise a person's explicit
    instruction on the strength of three emails."""
    repo.existing = {"info@tool.com": {"verdict": "surface", "created_by": "founder"}}
    JUDGE._propose_rules("co-1", _judged("info@tool.com", ["hold"] * RULE_EVIDENCE))
    assert repo.taught == []


# ── Failure ─────────────────────────────────────────────────────────────────────

def test_a_message_the_model_could_not_be_asked_about_stays_for_the_next_pass():
    """Left as `review`, not quietened. A model call that failed is not evidence that a
    message needs nothing - and the sweep selects on `review`, so it comes back."""
    import inspect

    src = inspect.getsource(InboxJudge.sweep)
    assert 'eq("attention", "review")' in src
    assert "counts[\"failed\"] += len(batch)" in src


def test_the_held_list_exists_and_says_what_to_look_for():
    """Everything above `drop` is defended by "holding is safe, the message is still
    there". That is only true if somebody can look. Without this, hold is drop with a
    slower delivery and the learning can never be found wrong."""
    src = open("scripts/inbox_held.py", encoding="utf-8").read()
    assert "WHAT TO LOOK FOR" in src
    assert "false hold" in src
