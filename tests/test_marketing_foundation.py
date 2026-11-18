from types import SimpleNamespace
import pytest
from fastapi import HTTPException

from app.services.departments.marketing_foundation import build_documents, render_documents, DOCUMENTS
from app.repositories.marketing_foundation_repository import MarketingFoundationRepository, FoundationConflict
from app.api.v1.marketing_foundation_controller import access, EditDocument


class Store:
    def __init__(self):
        self.rows = []

    def table(self, name):
        assert name == 'marketing_foundation'
        return Query(self)


class Query:
    def __init__(self, db):
        self.db, self.filters, self.changes, self.inserts = db, {}, None, None

    def select(self, *_): return self
    def eq(self, key, value):
        self.filters[key] = value
        return self
    def update(self, changes):
        self.changes = changes
        return self
    def upsert(self, rows, **options):
        assert options['ignore_duplicates'] is True
        self.inserts = rows
        return self
    def execute(self):
        if self.inserts is not None:
            for row in self.inserts:
                if not any(r['company_id'] == row['company_id'] and r['document_key'] == row['document_key'] for r in self.db.rows):
                    self.db.rows.append(dict(row))
        rows = [r for r in self.db.rows if all(r.get(k) == v for k, v in self.filters.items())]
        if self.changes:
            for row in rows: row.update(self.changes)
        return SimpleNamespace(data=[dict(r) for r in rows])


@pytest.fixture
def repo():
    result = MarketingFoundationRepository()
    result._db = Store()
    return result


def test_prepare_uses_recorded_evidence_and_labels_gaps():
    docs = build_documents({'name': 'Acme', 'knowledge': 'Price: $10'}, {}, [])
    assert [d['document_key'] for d in docs] == list(DOCUMENTS)
    assert 'Price: $10' in docs[0]['content']
    assert 'None recorded' in docs[2]['content']
    assert all(d['status'] == 'draft' for d in docs)
    assert 'Competitor A' not in str(docs)


def test_embedded_memory_titles_and_brand_profile_are_reused():
    docs = build_documents({}, {}, [
        {'id': '1', 'content': 'Brand voice: plain Hinglish', 'memory_type': 'brand_voice', 'created_at': '2026-10-13'},
        {'id': '2', 'content': 'Brand profile: {"positioning": "for SaaS founders"}', 'memory_type': 'brand_profile'},
    ])
    assert 'plain Hinglish' in docs[3]['content']
    assert 'for SaaS founders' in docs[1]['content']
    assert docs[3]['sources'][2]['id'] == '1'


def test_reprepare_preserves_edits_and_save_is_tenant_scoped(repo):
    docs = [{k: v for k, v in d.items() if k != 'title'} for d in build_documents({}, {}, [])]
    repo.prepare('a', docs, 'editor')
    repo.prepare('b', docs, 'editor')
    saved = repo.save('a', 'brand_voice', 'Use Hinglish', 1, 'founder')
    assert saved['version'] == 2 and saved['status'] == 'reviewed'
    repo.prepare('a', docs, 'editor')
    assert next(r for r in repo.list('a') if r['document_key'] == 'brand_voice')['content'] == 'Use Hinglish'
    assert next(r for r in repo.list('b') if r['document_key'] == 'brand_voice')['version'] == 1
    with pytest.raises(FoundationConflict):
        repo.save('a', 'brand_voice', 'Stale edit', 1, 'editor')


def test_racing_update_is_rejected_after_read(repo, monkeypatch):
    repo._db.rows = [{'company_id': 'a', 'document_key': 'brand_voice', 'version': 2}]
    monkeypatch.setattr(repo, 'list', lambda _: [{'document_key': 'brand_voice', 'version': 1}])
    with pytest.raises(FoundationConflict):
        repo.save('a', 'brand_voice', 'Lost update', 1, 'editor')
    assert repo._db.rows[0]['version'] == 2


@pytest.mark.parametrize('full,departments,write,allowed', [
    (True, [], True, True), (False, [], False, False),
    (False, [{'name': 'Sales', 'authority_type': 'head'}], True, False),
    (False, [{'name': 'Marketing', 'authority_type': 'head'}], True, True),
    (False, [{'name': 'Marketing', 'authority_type': 'member'}], False, True),
    (False, [{'name': 'Marketing', 'authority_type': 'member'}], True, False),
])
def test_access(full, departments, write, allowed):
    auth = {'session': {'active_company_id': 'a'}}
    rbac = {'is_full_access': full, 'departments': departments}
    if allowed:
        assert access(auth, rbac, write=write) == 'a'
    else:
        with pytest.raises(HTTPException) as exc:
            access(auth, rbac, write=write)
        assert exc.value.status_code == 403


def test_full_document_context_and_empty_store():
    assert render_documents([]) == ''
    docs = build_documents({}, {}, [])
    docs[3]['content'] = 'x' * 5990 + 'END_MARKER'
    context = render_documents(docs)
    assert 'END_MARKER' in context
    assert all(title in context for title in DOCUMENTS.values())
    assert 'not proof' in context and 'Drafts require verification' in context


def test_an_article_reads_the_facts_and_voice_whole_the_strategies_opening_and_no_rivals():
    rows = [{'document_key': key, 'status': 'reviewed', 'version': 1, 'content': body} for key, body in (
        ('product_information', '# Product\n## Overview\nFACT ' + 'f' * 4000 + ' LAST_FACT'),
        ('brand_voice', '# Voice\n## Tone\nplain\n## Claims we never make\nNEVER_CLAIM'),
        ('marketing_strategy', '# Plan\n## 1. Buyer\nBUYER\n## 2. Positioning\nPOS\n## 3. Messaging\nMSG\n## 4. Channels\nCHANNELS'),
        ('content_strategy', '# Content\n## Goal\nGOAL\n## Content pillars\nPILLARS\n## 30-day calendar\nCALENDAR'),
        ('competitor_analysis', '# Rivals\n## Rival One\nRIVAL'))]
    article = render_documents(rows, for_article=True)
    assert 'LAST_FACT' in article and 'NEVER_CLAIM' in article
    assert 'MSG' in article and 'CHANNELS' not in article and 'PILLARS' in article and 'CALENDAR' not in article
    assert 'RIVAL' not in article and article.startswith('SHARED MARKETING FOUNDATION')
    # Everything else still reads the whole playbook.
    assert 'RIVAL' in render_documents(rows) and 'CALENDAR' in render_documents(rows)


def test_edit_limits():
    from pydantic import ValidationError
    company_id = '11111111-1111-1111-1111-111111111111'
    with pytest.raises(ValidationError): EditDocument(company_id=company_id, content='x' * 30001, version=1)
    with pytest.raises(ValidationError): EditDocument(company_id=company_id, content='ok', version=0)
    assert EditDocument(company_id=company_id, content='', version=1).content == ''


def test_workspace_switch_rejects_stale_editor():
    from uuid import UUID
    from app.api.v1.marketing_foundation_controller import same_workspace
    with pytest.raises(HTTPException) as exc:
        same_workspace('11111111-1111-1111-1111-111111111111', UUID('22222222-2222-2222-2222-222222222222'))
    assert exc.value.status_code == 409


def test_agent_reads_latest_marketing_documents_only(monkeypatch):
    from app.agents.base import EmployeeAgent
    from app.services.departments import marketing_foundation
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.company_id = 'a'
    calls = []
    monkeypatch.setattr(marketing_foundation, 'context', lambda company, **k: calls.append(company) or 'LATEST EDIT')
    assert agent._marketing_foundation_block('Sales') == ''
    assert agent._marketing_foundation_block('Marketing') == 'LATEST EDIT'
    assert calls == ['a']


def test_nested_writing_receives_foundation_but_foreign_work_does_not():
    from app.agents.marketing.content_base import ContentBaseAgent
    agent = ContentBaseAgent.__new__(ContentBaseAgent)
    agent.company_id, agent._task = 'a', 'Write a blog'
    agent._task_targets_foreign_site = lambda: False
    agent._research_handoff_from_task = lambda: ''
    agent._company_profile_line = lambda: 'Acme'
    agent._marketing_foundation_block = lambda **k: 'REVIEWED VOICE: Hinglish'
    agent._product_understanding_block = lambda: ''
    agent._sender_identity = lambda: ''
    agent._extra_llm_context = lambda _: ''
    agent._memory = SimpleNamespace(search=lambda *a, **kw: [])
    result = agent._grounded_context('Write', 'Source fact')
    assert 'REVIEWED VOICE: Hinglish' in result and 'Source fact' in result
    agent._task_targets_foreign_site = lambda: True
    result = agent._grounded_context('Write', 'Foreign source')
    assert 'Hinglish' not in result and 'Foreign source' in result


def test_api_conflict_and_company_scope(monkeypatch, repo):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.v1 import marketing_foundation_controller as controller
    from app.core.dependencies import get_current_user_with_session, get_rbac_context
    from app.services.departments import marketing_setup_progress
    monkeypatch.setattr(marketing_setup_progress, 'connections', lambda _: [])
    company_id = '11111111-1111-1111-1111-111111111111'
    docs = [{k: v for k, v in d.items() if k != 'title'} for d in build_documents({}, {}, [])]
    repo.prepare(company_id, docs, 'editor')
    monkeypatch.setattr(controller, 'MarketingFoundationRepository', lambda: repo)
    monkeypatch.setattr(repo, 'job', lambda _: None)
    app = FastAPI()
    app.include_router(controller.router)
    app.dependency_overrides[get_current_user_with_session] = lambda: {'session': {'active_company_id': company_id}, 'user_id': 'editor'}
    app.dependency_overrides[get_rbac_context] = lambda: {'is_full_access': True}
    with TestClient(app) as client:
        assert len(client.get('/marketing/foundation').json()['data']['documents']) == 5
        payload = {'company_id': company_id, 'content': 'Reviewed voice', 'version': 1}
        assert client.patch('/marketing/foundation/brand_voice', json=payload).status_code == 200
        assert client.patch('/marketing/foundation/brand_voice', json=payload).status_code == 409
        payload['company_id'] = '22222222-2222-2222-2222-222222222222'
        assert client.patch('/marketing/foundation/brand_voice', json=payload).status_code == 409
        app.dependency_overrides[get_rbac_context] = lambda: {'is_full_access': False, 'departments': []}
        assert client.get('/marketing/foundation').status_code == 403
