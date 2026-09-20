"""A conversation held on a phone has to survive being held on a phone.

Reported from the running product: WhatsApp worked end to end - Alex answered, ran an SEO
audit, delivered it - and the app showed no chat at all. The turns were in an in-process
cache, so the whole exchange was one deploy away from never having happened.

What matters here is not that a row gets written. It is that ONE conversation stays ONE
conversation: a founder who long-presses an answer to reply, or who comes back a week
later, must land in the same thread. A split history cannot be repaired afterwards,
because there is no longer a single answer to which session the conversation is.
"""

import pytest

from app.messaging import mirror


class FakeSessions:
    """Sessions with the real thing's defining property: (company, external_ref) is unique
    and the database, not the caller, is what enforces it."""

    def __init__(self):
        self.rows: list[dict] = []
        self.touched: list[str] = []

    def find_by_external_ref(self, company_id, external_ref):
        return next((r for r in self.rows
                     if r["company_id"] == company_id
                     and r["external_ref"] == external_ref), None)

    def create_session(self, company_id, title="New Chat", *, external_ref=None, **kw):
        if self.find_by_external_ref(company_id, external_ref):
            raise RuntimeError("duplicate key value violates unique constraint")
        row = {"id": f"s{len(self.rows) + 1}", "company_id": company_id,
               "title": title, "external_ref": external_ref}
        self.rows.append(row)
        return row

    def touch(self, session_id):
        self.touched.append(session_id)


class FakeMessages:
    def __init__(self):
        self.added: list[tuple] = []

    def add(self, session_id, role, content, metadata=None):
        self.added.append((session_id, role, content, metadata))
        return {"id": f"m{len(self.added)}"}


@pytest.fixture
def store(monkeypatch):
    sessions, messages = FakeSessions(), FakeMessages()
    import app.repositories.chat_repository as repo
    monkeypatch.setattr(repo, "ChatSessionRepository", lambda: sessions)
    monkeypatch.setattr(repo, "ChatMessageRepository", lambda: messages)
    return sessions, messages


REF = mirror.conversation_ref("whatsapp", "917307835248")


def test_the_exchange_lands_in_a_session(store):
    sessions, messages = store
    sid = mirror.mirror_turn("co-1", REF, "audit nucleoanalytics.com", "Score 79/100.",
                             platform="whatsapp")

    assert sid == sessions.rows[0]["id"]
    roles = [(r, c) for _, r, c, _ in messages.added]
    assert roles == [("user", "audit nucleoanalytics.com"),
                     ("assistant", "Score 79/100.")]


def test_a_second_message_continues_the_same_conversation(store):
    """The whole point. A new session per message would turn one thread into a pile."""
    sessions, messages = store
    first = mirror.mirror_turn("co-1", REF, "hi", "Hey Rahul!", platform="whatsapp")
    second = mirror.mirror_turn("co-1", REF, "and the report?", "Here it is.",
                                platform="whatsapp")

    assert first == second
    assert len(sessions.rows) == 1
    assert len(messages.added) == 4


def test_two_messages_at_once_do_not_split_the_conversation(store):
    """The unique index refuses the second insert; losing that race has to mean joining
    the winner, not failing and not starting a rival thread."""
    sessions, _ = store
    sessions.create_session("co-1", title="Whatsapp: hi", external_ref=REF)

    sid = mirror.mirror_turn("co-1", REF, "second arrival", "Answer.", platform="whatsapp")

    assert sid == sessions.rows[0]["id"]
    assert len(sessions.rows) == 1


def test_two_people_get_two_conversations(store):
    sessions, _ = store
    mirror.mirror_turn("co-1", REF, "hi", "Hey.", platform="whatsapp")
    mirror.mirror_turn("co-1", mirror.conversation_ref("whatsapp", "919999999999"),
                       "hi", "Hey.", platform="whatsapp")
    assert len({r["external_ref"] for r in sessions.rows}) == 2


def test_the_same_number_in_two_companies_stays_separate(store):
    """One founder, two workspaces. Merging them would show one company's work in another."""
    sessions, _ = store
    mirror.mirror_turn("co-1", REF, "hi", "Hey.", platform="whatsapp")
    mirror.mirror_turn("co-2", REF, "hi", "Hey.", platform="whatsapp")
    assert len(sessions.rows) == 2


def test_a_broken_mirror_never_raises(monkeypatch):
    """It runs after the answer has been delivered. Nothing it does may endanger that."""
    import app.repositories.chat_repository as repo

    def explode():
        raise RuntimeError("database is down")

    monkeypatch.setattr(repo, "ChatSessionRepository", explode)
    assert mirror.mirror_turn("co-1", REF, "hi", "Hey.", platform="whatsapp") is None


def test_nothing_is_written_for_an_empty_exchange(store):
    sessions, _ = store
    assert mirror.mirror_turn("co-1", REF, "", "", platform="whatsapp") is None
    assert sessions.rows == []


def test_the_title_says_where_it_happened_and_what_was_asked(store):
    sessions, _ = store
    mirror.mirror_turn("co-1", REF, "give me the SEO report", "Sure.", platform="whatsapp")
    assert sessions.rows[0]["title"] == "Whatsapp: give me the SEO report"


def test_a_long_first_message_does_not_become_the_title(store):
    sessions, _ = store
    mirror.mirror_turn("co-1", REF, "please " * 60, "Sure.", platform="whatsapp")
    title = sessions.rows[0]["title"]
    assert len(title) <= 80 and title.endswith("…")


def test_the_conversation_is_keyed_on_the_person_not_the_message_replied_to():
    """On WhatsApp a reply carries the id of the message it answers. Keying on that would
    open a new session every time someone long-pressed an answer to respond to it."""
    assert mirror.conversation_ref("whatsapp", "917307835248") == "whatsapp:917307835248"
    assert mirror.conversation_ref("whatsapp", "") == ""


# ── Where the mirror sits in the gateway ────────────────────────────────────────

def _msg(text="audit the site"):
    from app.messaging.events import InboundMessage, MessageKind, Platform
    order: list[str] = []
    m = InboundMessage(
        platform=Platform.WHATSAPP, workspace_id="pn", user_id="917307835248",
        channel_id="917307835248", user_name="Rahul", text=text,
        kind=MessageKind.DIRECT, thread_id="917307835248", event_id="wamid.test",
        reply=lambda _t: order.append("reply"),
        ack=lambda: order.append("ack"),
    )
    return m, order


def test_the_answer_goes_out_before_the_mirror_is_written(monkeypatch):
    """Ordering is the requirement, not an implementation detail: the person is holding a
    phone waiting, and a database write must never be in front of their answer."""
    from app.messaging import gateway as gw

    m, order = _msg()
    monkeypatch.setattr(gw.MessagingGateway, "_resolve_company",
                        lambda self, msg, q: ({"id": "co-1"}, None))
    monkeypatch.setattr(gw.MessagingGateway, "_ask_alex",
                        lambda self, c, t, msg, q=None: ("Score 79/100.", [], None))
    monkeypatch.setattr(gw.mirror if hasattr(gw, "mirror") else __import__(
        "app.messaging.mirror", fromlist=["x"]), "mirror_turn",
        lambda *a, **k: order.append("mirror"))

    gw.MessagingGateway()._process(m, m.text)
    assert order == ["ack", "reply", "mirror"]


def test_a_failed_mirror_does_not_break_the_reply(monkeypatch):
    from app.messaging import gateway as gw
    import app.messaging.mirror as mir

    m, order = _msg()
    monkeypatch.setattr(gw.MessagingGateway, "_resolve_company",
                        lambda self, msg, q: ({"id": "co-1"}, None))
    monkeypatch.setattr(gw.MessagingGateway, "_ask_alex",
                        lambda self, c, t, msg, q=None: ("Done.", [], None))
    monkeypatch.setattr(mir, "mirror_turn",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))

    with pytest.raises(RuntimeError):
        # Proves the stub really does raise, so the next assertion is meaningful rather
        # than passing because nothing was called.
        mir.mirror_turn("co-1", REF, "a", "b")
    gw.MessagingGateway()._process(m, m.text)
    assert "reply" in order
