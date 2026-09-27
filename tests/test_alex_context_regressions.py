"""Context continuity checks without external services or model calls."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.agents.auto_brief import compile_brief
from app.agents.job_file import JobFile, REQUEST_CHARS, RENDER_CHARS
from app.agents.ceo import agent as ceo_module
from app.agents.ceo.agent import CeoAgent, RECENT_TURNS, NEEDS_FOUNDER
from app.agents.ceo.memory import MemoryMixin


REQUEST = ('Write one paragraph for Cedar Bench. Audience: chair owners. '
           'Facts: repairs take two days. End exactly: "Send a photo." No discounts.')


@pytest.fixture(autouse=True)
def isolated_snapshots(monkeypatch):
    monkeypatch.setattr(ceo_module, "_snapshot_cache", {})


@pytest.mark.parametrize("correction,key,value", [
    ("Tone: warmer.", "tone", "warmer."),
    ("Audience: repair shops.", "audience", "repair shops."),
    ("Language: Hindi.", "language", "Hindi."),
])
def test_short_requirement_corrections_keep_the_rest_of_the_brief(correction, key, value):
    old = compile_brief(REQUEST)
    brief = compile_brief(correction, prior=old)
    assert brief["mode"] == "revision"
    assert brief["fields"][key]["value"] == value
    assert brief["fields"]["cta"]["value"] == "Send a photo."
    assert "two days" in brief["fields"]["facts"]["value"]
    assert old["fields"].get("tone") is None


def test_thank_you_does_not_erase_the_brief_or_replace_the_edit_target():
    original = JobFile.open(REQUEST)
    original.note("Alex", "constraint", "No discount claims")
    thanks = JobFile.open("thanks", prior=original.to_persist())
    followup = JobFile.open("Make it shorter", prior=thanks.to_persist(), history=[
        {"role": "user", "content": REQUEST},
        {"role": "assistant", "content": "Cedar Bench repairs chairs in two days. Send a photo."},
        {"role": "user", "content": "thanks"},
        {"role": "assistant", "content": "You're welcome!"},
    ])
    assert followup.brief_value("cta") == "Send a photo."
    assert "two days" in followup.previous_reply
    assert "You're welcome" not in followup.previous_reply
    assert "No discount claims" in followup.render()


def test_acknowledgement_after_explicit_new_task_preserves_team_notes():
    original = JobFile.open("New task. " + REQUEST)
    original.note("Alex", "constraint", "No discount claims")
    thanks = JobFile.open("okay", prior=original.to_persist())
    assert thanks.to_persist()["auto_brief"]["operation"] == "acknowledge only"
    assert "No discount claims" in thanks.render()


def test_new_unrelated_task_still_drops_old_context_after_thanks():
    prior = compile_brief("thanks", prior=compile_brief(REQUEST))
    brief = compile_brief("New task. Write an email about gardening.", prior=prior)
    assert brief["mode"] == "new task"
    assert "facts" not in brief["fields"] and "cta" not in brief["fields"]


def test_negative_tone_correction_retains_facts_and_other_requirements():
    brief = compile_brief("Tone: not too formal.", prior=compile_brief(REQUEST))
    assert brief["mode"] == "revision"
    assert brief["fields"]["tone"]["value"] == "not too formal."
    assert "two days" in brief["fields"]["facts"]["value"]


def test_courtesy_wording_requested_as_content_is_still_an_edit_target():
    job = JobFile.open("Translate this into Hindi", history=[
        {"role": "user", "content": "Write exactly: You're welcome!"},
        {"role": "assistant", "content": "You're welcome!"},
    ])
    assert job.previous_reply == "You're welcome!"


def test_long_request_retains_trailing_limit_and_marks_the_missing_middle():
    request = "Research this launch.\n" + "Background information. " * 300 + "\nNever publish. Budget limit is INR 1200."
    job = JobFile.open(request)
    assert job.request.startswith("Research this launch.")
    assert job.request.endswith("Budget limit is INR 1200.")
    assert "middle omitted" in job.request
    assert len(job.request) <= REQUEST_CHARS
    assert "Never publish" in job.render()
    assert len(job.render()) <= RENDER_CHARS


def test_long_previous_reply_keeps_its_ending_for_revisions():
    job = JobFile.open("Make it shorter", history=[
        {"role": "assistant", "content": "Introduction. " + "Body. " * 600 + "Closing: contact Dana."}])
    assert "Introduction." in job.previous_reply
    assert "Closing: contact Dana." in job.render()


def test_old_user_facts_survive_history_compaction_without_invented_assistant_facts():
    history = [{"role": "user", "content": "Client: Dana. Budget INR 1200. Do not send."},
               {"role": "assistant", "content": "Invented fact: budget is 999999."}]
    history.extend({"role": "user", "content": f"Change {i}"} for i in range(35))
    compact = MemoryMixin()._history_messages_fast(history)
    assert compact[-RECENT_TURNS:] == history[-RECENT_TURNS:]
    context = compact[0]["content"]
    assert "Dana" in context and "Do not send" in context
    assert "999999" not in context
    assert "current corrections" in context
    assert len(context) < 4000
    assert len(compact) == RECENT_TURNS + 1


@pytest.mark.parametrize("message", ["MRR?", "Dana?", "ads?", "Create a welcome email for Dana"])
def test_meaningful_short_and_creation_requests_load_company_memory(message):
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company-A"
    agent.documents_enabled = True
    agent._people_context = Mock(return_value="Dana's contact card")
    agent._memory = SimpleNamespace(search=Mock(return_value=[{"content": "Verified company fact"}]))
    assert "Verified company fact" in agent._auto_context(message)
    agent._memory.search.assert_called_once_with("company-A", message, 4)


@pytest.mark.parametrize("message", ["hi", "thanks!", "", "???"])
def test_greetings_and_empty_messages_still_skip_recall(message):
    agent = CeoAgent.__new__(CeoAgent)
    agent.documents_enabled = True
    agent._people_context = Mock()
    assert agent._auto_context(message) is None
    agent._people_context.assert_not_called()


def prompt_agent(monkeypatch, cid="company-A", departments=None):
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = cid
    agent.local_time = None
    agent._collect = Mock(side_effect=lambda tasks, defaults: {**defaults, "departments": departments or []})
    monkeypatch.setattr(ceo_module, "build_system_prompt", lambda **data: f"{data['company']['name']} | Now: cached time\n{data['company'].get('description', '')}")
    return agent


def test_company_profile_changes_bust_snapshot_but_unchanged_profile_reuses_it(monkeypatch):
    agent = prompt_agent(monkeypatch)
    company = {"id": "company-A", "name": "Old name", "description": "Old product"}
    agent._build_prompt(company)
    agent._build_prompt(dict(company))
    assert agent._collect.call_count == 1
    changed = agent._build_prompt({**company, "name": "New name", "description": "New product"})
    assert "New product" in changed and "Old product" not in changed
    assert agent._collect.call_count == 2
    other = prompt_agent(monkeypatch, "company-B")
    assert "Other company" in other._build_prompt({"id": "company-B", "name": "Other company"})
    assert other._collect.call_count == 1


def test_failed_roster_read_does_not_cache_a_partial_snapshot(monkeypatch):
    agent = prompt_agent(monkeypatch)
    agent._collect.side_effect = lambda tasks, defaults: {**defaults, "departments": None}
    agent._cached_departments = lambda: [{"name": "Marketing"}]
    agent._build_prompt({"id": agent.company_id, "name": "Acme"})
    assert agent.company_id not in ceo_module._snapshot_cache


def test_local_clock_replacement_treats_client_text_literally(monkeypatch):
    agent = prompt_agent(monkeypatch)
    agent.local_time = r"2026-09-27 15:00 \ UTC"
    assert agent.local_time in agent._build_prompt({"id": agent.company_id, "name": "Acme"})


@pytest.mark.parametrize("current", ["", "Fresh turn snapshot"])
def test_clarification_never_uses_an_expired_shared_snapshot(monkeypatch, current):
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company-A"
    agent._company_snapshot = current
    ceo_module._snapshot_cache[agent.company_id] = (time.time() - 10000, "Expired company facts", [])
    seen = []
    def respond(*args, **kwargs):
        seen.extend(kwargs["messages"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Verified answer"))])
    monkeypatch.setattr(ceo_module, "_llm_call", respond)
    assert agent._make_alex_reply_fn("Draft")("Who?") == "Verified answer"
    assert "Expired company facts" not in seen[0]["content"]
    if current:
        assert current in seen[0]["content"]


@pytest.mark.parametrize("failure", [False, True])
def test_failed_clarification_does_not_tell_a_specialist_to_invent_facts(monkeypatch, failure):
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company-A"
    def respond(*args, **kwargs):
        if failure:
            raise RuntimeError("provider unavailable")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=""))])
    monkeypatch.setattr(ceo_module, "_llm_call", respond)
    answer = agent._make_alex_reply_fn("Draft")("Which address?")
    assert answer.startswith(NEEDS_FOUNDER)
    assert "Which address?" in answer


@pytest.mark.parametrize("explicit", [None, "explicit-thread"])
def test_stream_uses_session_thread_for_rejection_context_and_side_effect_links(explicit):
    agent = CeoAgent.__new__(CeoAgent)
    agent._thread_id = "chat-session"
    async def scenario():
        stream = agent.run_stream({"id": "company-A"}, [], "hello", thread_id=explicit)
        await anext(stream)  # initialization only; no provider or database call
        await stream.aclose()
    asyncio.run(scenario())
    assert agent._thread_id == (explicit or "chat-session")


def test_chat_service_passes_original_history_to_agent_before_compaction(monkeypatch):
    from app.services import chat_service
    service = chat_service.ChatService.__new__(chat_service.ChatService)
    history = [{"role": "user", "content": "Original requirement"}] + [
        {"role": "assistant", "content": f"Reply {i}"} for i in range(40)]
    service._sessions = SimpleNamespace(belongs_to_company=lambda *_: True, get_session=lambda *_: {})
    service._messages = SimpleNamespace(get_by_session=lambda _: history)
    captured = {}
    class Stop(Exception):
        pass
    class Agent:
        def __init__(self, cid):
            captured["company"] = cid
        def run(self, company, messages, request):
            captured["history"] = messages
            raise Stop()
    monkeypatch.setattr(chat_service, "CeoAgent", Agent)
    monkeypatch.setattr(chat_service, "_augment_user_message", lambda msg, _: msg)
    with pytest.raises(Stop):
        service.send_message("company-A", {"id": "company-A"}, "Continue", session_id="session")
    assert captured["history"][0]["content"] == "Original requirement"
    assert len(captured["history"]) == len(history)
