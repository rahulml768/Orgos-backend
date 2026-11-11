"""An empty turn is not reported as work done."""

from app.agents.ceo.empty_reply import empty_turn_reply


def test_nothing_happened_so_nothing_is_claimed():
    for none in (None, [], ()):
        reply = empty_turn_reply(none)
        assert "details below" not in reply and "Done" not in reply
        assert reply.endswith("?")


def test_something_happened_so_it_points_to_it():
    assert empty_turn_reply([{"type": "task_created"}]) == "Done - see the details below."
