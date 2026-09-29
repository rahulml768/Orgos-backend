"""The audit's staging and brand-voice checks: principles, not phrase lists, and our
voice guide applied only to our own copy. Pure/mocked: no network, no LLM."""

import re
from types import SimpleNamespace

from app.agents.marketing.quality_gate import QualityGateMixin


class _Gate(QualityGateMixin):
    def __init__(self, *, client: bool, guide: str):
        self.company_id = "c1"
        self._client = client
        rows = [{"content": guide}] if guide else []
        self._memory = SimpleNamespace(search_by_type=lambda *a, **k: rows)
        self.calls = []

    def _task_targets_foreign_site(self) -> bool:
        return self._client

    def _editorial_json(self, system, user, *, max_tokens=6000):
        self.calls.append((system, user))
        return {"issues": []}


def test_staging_is_a_principle_not_a_phrase_list():
    audit = QualityGateMixin._AUDIT_COPY
    assert "6. staging" in audit
    # A quoted phrase in an instruction is one the model copies or writes around.
    assert re.findall(r"'[^']{3,}'", audit) == []


def test_our_copy_is_checked_against_our_voice_guide():
    gate = _Gate(client=False, guide="Short sentences. Never say 'solutions'.")
    status, issues = gate._audit_copy("Some copy.", "Write a post", "material")
    system, user = gate.calls[0]
    assert "7. voice" in system
    assert "VOICE GUIDE:\nShort sentences." in user
    assert status == "reviewed" and issues == []


def test_client_copy_is_not_held_to_our_voice_guide():
    gate = _Gate(client=True, guide="Short sentences.")
    gate._audit_copy("Some copy.", "Write NCA's blog", "material")
    system, user = gate.calls[0]
    assert "7. voice" not in system and "VOICE GUIDE" not in user


def test_no_guide_on_file_means_no_voice_check():
    gate = _Gate(client=False, guide="")
    gate._audit_copy("Some copy.", "Write a post", "material")
    system, user = gate.calls[0]
    assert "7. voice" not in system and "VOICE GUIDE" not in user


def test_voice_finding_blocks_like_any_audit_issue():
    gate = _Gate(client=False, guide="No jargon.")
    gate._editorial_json = lambda s, u, **k: {"issues": [
        {"type": "voice", "quote": "synergise the stack", "why": "rule: no jargon"}]}
    status, issues = gate._audit_copy("We synergise the stack for you.", "brief", "m")
    assert status == "needs_revision"
    assert issues and issues[0].startswith('voice: "synergise the stack"')
