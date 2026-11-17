"""The founder's three answers: kept, replaced, cleared, shown, and used as a post's way in and its source."""

from types import SimpleNamespace

import pytest

from app.services.content import founder_voice


class Memory:
    def __init__(self):
        self.rows, self.n = [], 0

    def get_by_type(self, company_id, memory_type, limit=20):
        return [r for r in reversed(self.rows) if r["company_id"] == company_id and r["memory_type"] == memory_type][:limit]

    def save(self, company_id, memory_type, title=None, content="", source="", permanent=False, **kw):
        self.n += 1
        row = {"id": str(self.n), "company_id": company_id, "memory_type": memory_type,
               "content": f"{title}: {content}", "created_at": f"2026-11-17T10:00:{self.n:02d}", "permanent": permanent}
        self.rows.append(row)
        return row

    def delete_ids(self, ids):
        self.rows = [r for r in self.rows if r["id"] not in ids]
        return len(ids)


@pytest.fixture
def memory(monkeypatch):
    m = Memory()
    monkeypatch.setattr(founder_voice, "_repo", lambda: m)
    return m


def test_an_answer_is_kept_for_good_and_a_new_one_replaces_it(memory):
    founder_voice.save("co", "story", "A twelve page brief  took a whole day.")
    item = founder_voice.save("co", "story", "A long brief took a whole day to plan.")
    assert item["answer"] == "A long brief took a whole day to plan." and item["key"] == "story"
    assert len(memory.rows) == 1 and memory.rows[0]["permanent"] is True
    founder_voice.save("co", "story", "")
    assert memory.rows == [] and founder_voice.questions("co")[0]["answer"] == ""
    with pytest.raises(KeyError):
        founder_voice.save("co", "nonsense", "x")


def test_the_answers_become_angles_and_a_source_in_the_founders_words(memory):
    founder_voice.save("co", "belief", "Agencies do not have a tool problem, they have a hand-off problem.")
    founder_voice.save("co", "moment", "Paste a brief, get every subtask with a date and an owner.")
    assert [q["key"] for q in founder_voice.questions("co")] == ["story", "belief", "moment"]
    angles = founder_voice.as_angles("co")
    assert angles[0].startswith("the founder's view") and "hand-off problem" in angles[0]
    source = founder_voice.as_source("co")
    assert "IN THEIR OWN WORDS" in source and "Paste a brief" in source
    assert founder_voice.as_source("other-co") == ""


def test_the_questions_can_be_read_and_answered_through_the_api(monkeypatch, memory):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.v1 import marketing_foundation_controller as controller
    from app.core.dependencies import get_current_user_with_session, get_rbac_context
    company_id = "11111111-1111-1111-1111-111111111111"
    app = FastAPI()
    app.include_router(controller.router)
    app.dependency_overrides[get_current_user_with_session] = lambda: {'session': {'active_company_id': company_id}, 'user_id': 'u'}
    app.dependency_overrides[get_rbac_context] = lambda: {'is_full_access': True}
    with TestClient(app) as client:
        got = client.get('/marketing/foundation/voice').json()['data']
        assert [q['key'] for q in got['questions']] == ['story', 'belief', 'moment'] and got['can_edit'] is True
        saved = client.put('/marketing/foundation/voice/story', json={'company_id': company_id, 'answer': 'Why we began.'})
        assert saved.status_code == 200 and saved.json()['data']['answer'] == 'Why we began.'
        assert client.put('/marketing/foundation/voice/nope', json={'company_id': company_id, 'answer': 'x'}).status_code == 404
        other = '22222222-2222-2222-2222-222222222222'
        assert client.put('/marketing/foundation/voice/story', json={'company_id': other, 'answer': 'x'}).status_code == 409
        assert client.put('/marketing/foundation/voice/story', json={'company_id': company_id, 'answer': 'x' * 1201}).status_code == 422
        app.dependency_overrides[get_rbac_context] = lambda: {'is_full_access': False,
                                                             'departments': [{'name': 'Marketing', 'authority_type': 'member'}]}
        assert client.get('/marketing/foundation/voice').status_code == 200
        assert client.put('/marketing/foundation/voice/story', json={'company_id': company_id, 'answer': 'x'}).status_code == 403


def test_a_post_takes_its_way_in_from_the_founder_first_then_the_playbook(monkeypatch, memory):
    from app.agents.marketing.social_copy import SocialCopyMixin
    founder_voice.save("co", "story", "A long brief took a whole day to plan.")
    strategy = ("## 1. Ideal customer profile\nSmall agencies juggling tools.\n\n## 3. Messaging framework\n"
                "Objection: AI gets owners wrong. Answer: you review every task.\n\n## 4. Channels\nIgnored.")
    monkeypatch.setattr("app.repositories.marketing_foundation_repository.MarketingFoundationRepository",
                        lambda: SimpleNamespace(list=lambda cid: [{"document_key": "marketing_strategy", "content": strategy,
                                                                   "version": 2, "updated_at": "t"}]))

    class Writer(SocialCopyMixin):
        company_id = "co"
    w = Writer()
    w._ANGLE_CACHE = {}
    asked = []
    w.llm_json = lambda instruction, evidence="", **k: asked.append(evidence) or {
        "angles": ["The buyer fears AI gets owners wrong; they review every task.", "Small agencies juggle tools."]}
    angles = w.post_angles()
    assert angles[0].startswith("the founder's own reason") and angles[1].startswith("The buyer fears")
    # Only the sections a way in comes from are read, and they are read once.
    assert "Messaging framework" in asked[0] and "Ignored." not in asked[0]
    w.post_angles()
    assert len(asked) == 1
    # Read for the topic asked about, and kept per topic.
    w.post_angles("AI Task Creation")
    assert len(asked) == 2
    # Taken in turn, so every other post opens on the founder; the turn moves where both lists start.
    founder_voice.save("co", "belief", "Agencies have a hand-off problem.")
    angles = w.post_angles()
    assert [a[:12] for a in angles] == ["the founder'", "The buyer fe", "the founder'", "Small agenci"]
    assert "hand-off" in w.post_angles(turn=1)[0] and w.post_angles(turn=1)[1].startswith("Small agencies")


def test_the_claim_check_counts_the_founders_answers_as_said(memory, monkeypatch):
    from app.agents.marketing.social_copy import SocialCopyMixin
    founder_voice.save("co", "moment", "Paste a brief, get every subtask with a date and an owner.")
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository",
                        lambda: SimpleNamespace(get_company=lambda cid: {"description": "Work management."}))

    class Writer(SocialCopyMixin):
        company_id = "co"

        def _brand_profile_block(self):
            return ""
    assert "Paste a brief, get every subtask" in Writer().claim_sources()
