"""Closing the loop on a question Alex asked without being asked to.

He could already ask ("what came out of that call?") and had nowhere to remember asking, so
the founder could not answer anywhere: email is outbound-only, the dashboard is a display,
and a Slack reply in the channel was dropped by the adapter's mention-only rule.

Two paths fix that and both are tested here. The Slack thread is the direct one - a reply
where the question was asked is unambiguously its answer. The prompt block is the general
one - Alex carries the question into every conversation on any channel until it's answered.

The dangerous half is the Slack change: letting non-mention channel messages through is
exactly how a bot starts barging into conversations it was never part of. So most of these
tests are about what must stay ignored.
"""

import pytest

from app.messaging.adapters.slack import SlackAdapter
from app.messaging.events import InboundMessage, MessageKind, Platform
from app.messaging.gateway import MessagingGateway


def _event(**over):
    """A Slack Events API envelope for a channel message."""
    event = {"type": "message", "channel": "C1", "channel_type": "channel",
             "user": "U9", "ts": "1700.2", "text": "went well, they want pricing by Friday"}
    event.update(over.pop("event", {}))
    payload = {"type": "event_callback", "team_id": "T1", "event_id": "Ev1",
               "event": event, "authorizations": [{"user_id": "UBOT"}]}
    payload.update(over)
    return payload


@pytest.fixture(autouse=True)
def _no_name_lookup(monkeypatch):
    """_user_name calls Slack. Nothing here is about display names."""
    monkeypatch.setattr(SlackAdapter, "_user_name", lambda self, uid: "rahul")


# ── The adapter: what reaches the gateway at all ──────────────────────────────

def test_a_thread_reply_in_a_channel_is_passed_up_tagged():
    """It might answer something we asked there. The adapter cannot know - that needs the
    question store - so it passes it up marked, and the gateway decides."""
    msg = SlackAdapter().parse({}, _to_bytes(_event(event={"thread_ts": "1699.1"})))
    assert msg is not None
    assert msg.thread_reply is True
    assert msg.thread_id == "1699.1"


def test_a_plain_channel_message_is_still_ignored():
    """The mention-only rule is what stops the bot answering every conversation it can
    see. Only THREAD replies got the exception."""
    assert SlackAdapter().parse({}, _to_bytes(_event())) is None


def test_a_dm_is_not_a_thread_reply():
    msg = SlackAdapter().parse({}, _to_bytes(_event(event={"channel_type": "im"})))
    assert msg is not None
    assert msg.thread_reply is False
    assert msg.kind is MessageKind.DIRECT


def test_a_mention_is_not_a_thread_reply():
    msg = SlackAdapter().parse({}, _to_bytes(_event(
        event={"type": "app_mention", "text": "<@UBOT> status?"})))
    assert msg is not None
    assert msg.thread_reply is False
    assert msg.kind is MessageKind.MENTION


def test_our_own_thread_message_is_never_a_reply_to_ourselves():
    """The bot posts the question IN the thread. Reading that back as an answer is an
    infinite conversation with itself."""
    assert SlackAdapter().parse({}, _to_bytes(_event(
        event={"thread_ts": "1699.1", "bot_id": "B1"}))) is None
    assert SlackAdapter().parse({}, _to_bytes(_event(
        event={"thread_ts": "1699.1", "user": "UBOT"}))) is None


def _to_bytes(payload):
    import json
    return json.dumps(payload).encode()


# ── The gateway: whose thread is it ───────────────────────────────────────────

def _msg(**over):
    base = dict(platform=Platform.SLACK, workspace_id="T1", user_id="U9",
                text="went well", channel_id="C1", thread_id="1699.1",
                kind=MessageKind.MENTION, thread_reply=True)
    base.update(over)
    return InboundMessage(**base)


class FakeQuestions:
    def __init__(self, row=None):
        self.row, self.answered, self.looked_up = row, [], []

    def find_open_for_ref(self, platform, channel_id, thread_id):
        self.looked_up.append((platform, channel_id, thread_id))
        return self.row

    def answer(self, question_id, company_id, answer=""):
        self.answered.append((question_id, company_id, answer))
        return {"id": question_id}


@pytest.fixture
def wired(monkeypatch):
    """Gateway with Alex and the question store stubbed out."""
    state = {"asked": [], "replied": [], "questions": FakeQuestions()}

    monkeypatch.setattr(
        "app.repositories.open_question_repository.OpenQuestionRepository",
        lambda: state["questions"])
    monkeypatch.setattr(MessagingGateway, "_resolve_company",
                        lambda self, msg, question=None: ({"id": "c1", "name": "OurCo"}, ""))
    monkeypatch.setattr(MessagingGateway, "_ask_alex",
                        lambda self, company, text, msg, question=None:
                        state["asked"].append({"text": text, "question": question})
                        or ("Logged.", [], None))
    monkeypatch.setattr("app.agents.ceo.agent._invalidate_snapshot", lambda cid: None)
    return state


def test_a_reply_in_someone_elses_thread_is_ignored_entirely(wired):
    """Not our thread means we were never in that conversation - so no answer, and not
    even the 'seen' emoji, which would announce that the bot reads every thread."""
    acked = []
    MessagingGateway()._process(_msg(ack=lambda: acked.append(True)), "went well")

    assert wired["asked"] == []
    assert acked == []


def test_a_reply_in_our_thread_reaches_alex_with_the_question(wired):
    wired["questions"].row = {"id": "q1", "subject_label": "Pricing call - Northwind",
                              "question": "What came out of it?"}
    MessagingGateway()._process(_msg(), "went well, pricing by Friday")

    assert len(wired["asked"]) == 1
    assert wired["asked"][0]["question"]["id"] == "q1"


def test_answering_in_the_thread_closes_the_question(wired):
    """A reply where the question was asked IS the answer - no judgement call, so it is
    closed deterministically rather than left to the model to remember."""
    wired["questions"].row = {"id": "q1", "subject_label": "Pricing call",
                              "question": "What came out of it?"}
    MessagingGateway()._process(_msg(), "went well, pricing by Friday")

    assert wired["questions"].answered == [("q1", "c1", "went well, pricing by Friday")]


def test_a_lookup_failure_fails_closed(wired, monkeypatch):
    """A store that errored is not permission to speak in a thread we may have nothing to
    do with."""
    class Broken:
        def find_open_for_ref(self, *a):
            raise RuntimeError("db down")

    monkeypatch.setattr(
        "app.repositories.open_question_repository.OpenQuestionRepository", lambda: Broken())
    MessagingGateway()._process(_msg(), "went well")

    assert wired["asked"] == []


def test_an_ordinary_mention_is_unaffected(wired):
    """Everything above is new behaviour for thread replies only. A mention must still
    work exactly as before, with no question attached."""
    MessagingGateway()._process(_msg(thread_reply=False), "what's overdue?")

    assert len(wired["asked"]) == 1
    assert wired["asked"][0]["question"] is None


# ── The framing Alex receives ─────────────────────────────────────────────────

def test_the_answer_is_framed_as_an_answer():
    """Without the question attached, the reply lands as a sentence about nothing -
    'went well, they want pricing by Friday' with no idea who 'they' are."""
    framed = MessagingGateway._frame(
        "went well, pricing by Friday", _msg(user_name="rahul"),
        {"subject_label": "Pricing call - Northwind", "question": "What came out of it?"})

    assert "Pricing call - Northwind" in framed
    assert "What came out of it?" in framed
    assert "went well, pricing by Friday" in framed
    # The point of capturing it at all.
    assert "track_commitment" in framed
    # And the two ways this goes wrong.
    assert "Do NOT re-ask" in framed
    assert "do NOT invent" in framed


def test_framing_without_a_question_is_the_ordinary_chat_frame():
    framed = MessagingGateway._frame("what's overdue?", _msg(thread_reply=False))
    assert "ANSWER TO A QUESTION" not in framed
    assert "what's overdue?" in framed


# ── Alex's prompt: the general path, any channel ──────────────────────────────

def _prompt(**over):
    from app.agents.ceo.agent import build_system_prompt
    args = dict(company={"name": "OurCo"}, connected_integrations=[], departments=[])
    args.update(over)
    return build_system_prompt(**args)


def test_an_unanswered_question_is_carried_into_every_conversation():
    """The whole point of B: the founder replies wherever they like - chat page, DM,
    anywhere - and Alex still knows he is waiting on them."""
    p = _prompt(open_questions=[{
        "id": "q1", "asked_at": "2026-08-06T10:00:00Z",
        "subject_label": "Pricing call - Northwind", "question": "What came out of it?"}])

    assert "STILL WAITING ON THEM (1)" in p
    assert "[q1]" in p
    assert "Pricing call - Northwind" in p
    assert "resolve_open_question" in p


def test_the_prompt_says_not_to_hijack_the_conversation():
    """A founder opens a chat for their own reason. Leading with your unanswered question
    is how a chief of staff becomes a nag."""
    p = _prompt(open_questions=[{"id": "q1", "question": "What came out of it?"}])
    assert "only when it FITS" in p
    assert "ask ONCE per conversation at most" in p


def test_no_questions_means_no_block():
    """An empty section is prompt weight on every single turn for nothing."""
    assert "STILL WAITING ON THEM" not in _prompt()
    assert "STILL WAITING ON THEM" not in _prompt(open_questions=[])


def test_the_tool_exists_and_wants_their_actual_words():
    from app.agents.ceo.agent import _HANDLER_TOOLS
    tool = next(t["function"] for t in _HANDLER_TOOLS
                if t["function"]["name"] == "resolve_open_question")
    assert set(tool["parameters"]["required"]) == {"question_id", "answer"}
    assert "their words" in tool["description"]


def test_the_unsupervised_pass_cannot_close_questions():
    """The proactive review runs with no one watching. Closing a question the founder
    never answered would erase the only record that we are still waiting."""
    from app.services.company.proactive_service import SAFE_TOOLS
    assert "resolve_open_question" not in SAFE_TOOLS
