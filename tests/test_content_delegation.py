"""
Delegated content work must go through a write_* tool.

Regression: the human-touch gate, word-count enforcement and file publishing all live
inside the write_* tools (`_humanize_publish`). But the base class told a delegated leaf
specialist "write the content directly; only call tools if you need a live fact you
cannot infer", and `force_tool` was False for a leaf at depth>=1 - so Blake typed prose
straight into his reply and skipped every one of them. Un-humanised copy and a 762-word
"1000-word" draft shipped while the gate sat there working perfectly, never called.
"""

from app.agents.marketing.content_base import ContentBaseAgent


class _Leaf(ContentBaseAgent):
    """A content specialist with no team (Blake). Skips the real __init__ so the test
    stays pure - no DB, no LLM, no network."""
    def __init__(self):  # noqa: D107 - intentionally does not call super()
        self._children = []


class _Director(ContentBaseAgent):
    """A content-side agent that DOES have a team - must keep delegating, not writing."""
    def __init__(self):  # noqa: D107
        self._children = [{"role": "content_writer"}]


def test_leaf_specialist_is_forced_to_use_a_tool_when_delegated():
    """Without this, force_tool is False for a leaf at depth>=1 -> tool_choice='auto'
    -> the model is free to narrate prose and bypass the quality gate."""
    assert ContentBaseAgent._force_tool_on_delegate(_Leaf()) is True


def test_delegated_leaf_is_told_to_call_the_tool_not_write_prose():
    suffix = _Leaf()._delegated_task_suffix().lower()
    assert "calling" in suffix or "call" in suffix
    assert "do not write the content directly" in suffix
    # The old instruction actively caused the bug - it must be gone.
    assert "write the content directly; only call tools" not in suffix


def test_delegated_leaf_is_told_to_pass_word_count():
    assert "word_count" in _Leaf()._delegated_task_suffix()


def test_director_still_delegates_instead_of_writing():
    """Directors have a team; the base behaviour (delegate, don't write) must survive."""
    suffix = _Director()._delegated_task_suffix().lower()
    assert "delegate" in suffix
    assert "do not write content yourself" in suffix
