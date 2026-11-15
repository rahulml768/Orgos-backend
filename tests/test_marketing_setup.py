from types import SimpleNamespace
import pytest
from app.services.departments import marketing_setup as setup


@pytest.fixture(autouse=True)
def offline_progress(monkeypatch):
    from app.services.departments import marketing_setup_progress
    monkeypatch.setattr(setup, 'publish_progress', lambda *a: None)
    monkeypatch.setattr(marketing_setup_progress, 'analytics_evidence', lambda *a: {})
    # No site visits: the build signals and a rival's own home page are read over the network.
    monkeypatch.setattr('app.services.seo.tech_signals.tech_signals', lambda website: [])
    monkeypatch.setattr(setup, '_own_home_page', lambda name, host: [])
    monkeypatch.setattr('app.services.content.competitor_domain_resolver.probe_own_site',
                        lambda name, about='': None)
    # The full strategy is a model call of its own; the documents these tests check stand without it.
    monkeypatch.setattr('app.services.departments.strategy_document.write', lambda *a, **kw: '')


def test_discovery_rejects_unsourced_quotes_and_own_site():
    hits = [{'url': 'https://rival.example/product', 'content': 'Our AI organization coordinates specialists for founders.'},
            {'url': 'https://our.example', 'content': 'Our AI organization coordinates specialists for founders.'}]
    quote = hits[0]['content']
    candidates = [
        {'name': 'Us', 'url': 'https://our.example', 'quote': quote},
        {'name': 'Invented', 'url': 'https://fake.example', 'quote': quote},
        {'name': 'Wrong quote', 'url': hits[0]['url'], 'quote': 'Invented statement about an AI organization for founders.'},
        {'name': 'Rival', 'url': hits[0]['url'], 'quote': quote, 'reason': 'Same buyer'},
    ]
    out = setup.grounded_candidates(candidates, hits, 'https://our.example')
    assert [c['name'] for c in out] == ['Rival']
    assert out[0]['status'] == 'proposed competitor'


def test_documents_reject_incomplete_model_output(monkeypatch):
    monkeypatch.setattr(setup, 'ask_json', lambda *a: {'documents': {'product_information': 'Only one'}})
    with pytest.raises(ValueError): setup.write_documents({}, [], None)


def test_documents_keep_plan_and_sources(monkeypatch):
    prompts = []
    def ask(prompt, tokens):
        prompts.append(prompt)
        return {'documents': {key: '# Prepared document' for key in setup.DOCUMENTS}}
    monkeypatch.setattr(setup, 'ask_json', ask)
    docs = setup.write_documents({'company': {'website': 'https://our.example'}},
        [{'name': 'Rival', 'url': 'https://rival.example'}], {'weeks': [{'week': 1, 'theme': 'Founder-owned plan'}]})
    assert len(docs) == 5 and 'Founder-owned plan' in prompts[0]
    assert all(any(s['kind'] == 'growth_plan' for s in d['sources']) for d in docs)


def test_worker_preserves_reviewed_docs_and_uses_existing_plan(monkeypatch):
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.services.company.onboarding_service import OnboardingService
    from app.services.company import growth_plan_service as growth
    from app.services.departments import founder_plan
    updates, finishes = [], []
    job = {'company_id': 'a', 'status': 'queued', 'attempts': 0, 'version': 1}
    repo = SimpleNamespace(job=lambda _: job, claim_job=lambda _: dict(job, version=2),
        list=lambda _: [{'document_key': 'brand_voice', 'status': 'reviewed', 'version': 7},
                       {'document_key': 'product_information', 'status': 'draft', 'version': 1}],
        prepare=lambda *args: None,
        progress_job=lambda *args: None,
        replace_draft=lambda *args: updates.append(args), finish_job=lambda *args: finishes.append(args))
    monkeypatch.setattr(setup, 'MarketingFoundationRepository', lambda: repo)
    monkeypatch.setattr(CompanyRepository, 'get_by_id', lambda *a: {'knowledge': 'Recorded facts'})
    monkeypatch.setattr(DepartmentRepository, 'get_by_company', lambda *a: [{'name': 'Marketing', 'status': 'active'}])
    monkeypatch.setattr(setup, 'discover', lambda _: [])
    monkeypatch.setattr(OnboardingService, '_ensure_brand_strategy', lambda *a, **kw: {})
    monkeypatch.setattr(OnboardingService, '_ensure_brand_voice', lambda *a, **kw: {})
    monkeypatch.setattr(growth, 'gather', lambda _: {})
    monkeypatch.setattr(founder_plan, 'thread', lambda _: {'plan': {'weeks': [{'week': 1}]}})
    monkeypatch.setattr(growth, 'open_plan_thread', lambda _: pytest.fail('Must reuse the plan'))
    monkeypatch.setattr(setup, 'write_documents', lambda *a: [
        {'document_key': key, 'content': 'Prepared', 'sources': []} for key in setup.DOCUMENTS])
    setup.MarketingSetup().run_one('a')
    assert len(updates) == 1 and updates[0][1]['document_key'] == 'product_information'
    assert finishes[-1][1:3] == ('ready', 'complete')


def test_running_job_is_not_claimed_twice(monkeypatch):
    from datetime import datetime, timezone
    repo = SimpleNamespace(job=lambda _: {'status': 'running', 'attempts': 1,
        'updated_at': datetime.now(timezone.utc).isoformat()}, claim_job=lambda _: pytest.fail('busy lease'))
    monkeypatch.setattr(setup, 'MarketingFoundationRepository', lambda: repo)
    setup.MarketingSetup().run_one('a')


def test_install_enqueue_is_idempotent_and_ignores_inactive_marketing(monkeypatch):
    from app.repositories.department_repository import DepartmentRepository
    events = []
    monkeypatch.setattr(DepartmentRepository, 'get_by_company', lambda *a: [{'name': 'Marketing', 'status': 'paused'}])
    monkeypatch.setattr(setup, 'MarketingFoundationRepository', lambda: SimpleNamespace(enqueue=lambda c: events.append(c)))
    monkeypatch.setattr(setup.threading, 'Thread', lambda **kw: SimpleNamespace(start=lambda: events.append('started')))
    setup.enqueue('a')
    assert events == []
    monkeypatch.setattr(DepartmentRepository, 'get_by_company', lambda *a: [{'name': 'Marketing', 'status': 'active'}])
    setup.enqueue('a')
    assert events == ['a', 'started']


def test_setup_job_claim_and_finish_are_fenced_by_version():
    from app.repositories.marketing_foundation_repository import MarketingFoundationRepository
    row = {'company_id': 'a', 'status': 'queued', 'attempts': 0, 'version': 1}
    class Query:
        def __init__(self): self.filters, self.change = {}, {}
        def update(self, change): self.change = change; return self
        def eq(self, key, value): self.filters[key] = value; return self
        def execute(self):
            if not all(row.get(k) == v for k, v in self.filters.items()):
                return SimpleNamespace(data=[])
            row.update(self.change)
            return SimpleNamespace(data=[dict(row)])
    repo = MarketingFoundationRepository()
    repo._db = SimpleNamespace(table=lambda name: Query())
    original = dict(row)
    claimed = repo.claim_job(original)
    assert claimed['version'] == 2 and claimed['attempts'] == 1
    assert repo.claim_job(original) is None
    repo.finish_job(original, 'ready', 'complete')
    assert row['status'] == 'running'
    repo.progress_job(claimed, 'documents')
    assert row['stage'] == 'documents'
    repo.finish_job(claimed, 'ready', 'complete')
    assert row['status'] == 'ready' and row['version'] == 3


def test_a_sentence_the_evidence_never_stated_is_removed_by_exact_text(monkeypatch):
    docs = {'brand_voice': 'Tone is calm. Founded by a founder tired of juggling many SaaS tools. Short words.'}
    monkeypatch.setattr(setup, 'ask_json', lambda *a, **k: {'remove': {'brand_voice': [
        'Founded by a founder tired of juggling many SaaS tools.', 'Not in the document at all, so ignored.']}})
    out = setup.remove_unsupported(docs, {})
    assert 'juggling' not in out['brand_voice'] and 'Tone is calm.' in out['brand_voice']
    assert 'Needs your input' in out['brand_voice']


def test_a_broken_checker_leaves_the_documents_untouched(monkeypatch):
    docs = {'brand_voice': 'Tone is calm and clear for everyone reading.'}
    def boom(*a, **k): raise RuntimeError('model down')
    monkeypatch.setattr(setup, 'ask_json', boom)
    assert setup.remove_unsupported(docs, {}) == docs


def test_an_overlong_first_answer_gets_a_second_try_that_says_why(monkeypatch):
    seen = []
    good = {k: 'Readable content for this document.' for k in setup.DOCUMENTS}
    bad = {**good, 'brand_voice': 'x' * 7000}
    def fake(prompt, tokens=6000):
        seen.append(prompt)
        return {'documents': bad if len(seen) == 1 else good}
    monkeypatch.setattr(setup, 'ask_json', fake)
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: c)
    docs = setup.write_documents({'company': {'website': 'https://our.example'}}, [], None)
    assert len(docs) == 5 and 'REJECTED' in seen[1] and 'over 6000' in seen[1]


def test_a_refused_search_is_told_to_the_reader_in_the_competitor_document(monkeypatch):
    good = {k: 'Readable content for this document.' for k in setup.DOCUMENTS}
    monkeypatch.setattr(setup, 'ask_json', lambda *a, **k: {'documents': dict(good)})
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: c)
    saved = {'company': {'website': 'https://our.example'}, 'competitor_research': [{'name': 'Saved rival'}]}
    docs = setup.write_documents(saved, [], None, [], 'Web search is unavailable right now (HTTP 432).')
    competitor = next(d for d in docs if d['document_key'] == 'competitor_analysis')['content']
    assert competitor.startswith('> **Not re-checked.**') and '432' in competitor
    assert not next(d for d in docs if d['document_key'] == 'brand_voice')['content'].startswith('>')


def test_with_nothing_researched_the_competitor_page_asks_instead_of_guessing(monkeypatch):
    famous_but_unsourced = {k: 'Readable content for this document.' for k in setup.DOCUMENTS}
    famous_but_unsourced['competitor_analysis'] = '| HubSpot | https://hubspot.com | marketing automation |'
    monkeypatch.setattr(setup, 'ask_json', lambda *a, **k: {'documents': dict(famous_but_unsourced)})
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: c)
    docs = setup.write_documents({'company': {'website': 'https://our.example'}}, [], None, [], '')
    page = next(d for d in docs if d['document_key'] == 'competitor_analysis')['content']
    assert 'HubSpot' not in page                                    # the model's names never reach the founder
    assert 'No competitors researched yet' in page and 'Needs your input' in page
    assert next(d for d in docs if d['document_key'] == 'brand_voice')['content'].startswith('Readable')


def test_the_reason_search_was_refused_is_part_of_the_empty_page(monkeypatch):
    good = {k: 'Readable content for this document.' for k in setup.DOCUMENTS}
    monkeypatch.setattr(setup, 'ask_json', lambda *a, **k: {'documents': dict(good)})
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: c)
    docs = setup.write_documents({'company': {'website': 'https://our.example'}}, [], None, [],
                                 'Web search is unavailable right now (HTTP 432).')
    page = next(d for d in docs if d['document_key'] == 'competitor_analysis')['content']
    assert '432' in page and 'Needs your input' in page


def test_no_note_when_search_worked_or_found_competitors(monkeypatch):
    monkeypatch.setattr('app.core.tavily_client.unavailable_reason', lambda *a, **k: 'refused')
    assert setup.search_down_note([{'name': 'Rival'}]) == ''
    monkeypatch.setattr('app.core.tavily_client.unavailable_reason', lambda *a, **k: '')
    assert setup.search_down_note([]) == ''
    monkeypatch.setattr('app.core.tavily_client.unavailable_reason', lambda *a, **k: 'refused')
    assert setup.search_down_note([]) == 'refused'


def test_the_foundation_strategy_is_the_full_one_when_it_is_written(monkeypatch):
    from app.services.departments import strategy_document
    seen = {}

    def write(company_id, goal, *, foundation=None, limit=None):
        seen.update(foundation=foundation, limit=limit)
        return "# Marketing strategy\n## 1. Ideal customer profile\n..."

    monkeypatch.setattr(strategy_document, "write", write)
    docs = [{"document_key": k, "content": f"{k} text", "sources": [], "status": "draft", "version": 1}
            for k in setup.DOCUMENTS]
    fresh = {d["document_key"]: d["content"] for d in docs}
    strategy = strategy_document.write("c1", "the marketing strategy", foundation=fresh, limit=5800)
    assert strategy.startswith("# Marketing strategy") and seen["limit"] == 5800
    assert seen["foundation"]["product_information"] == "product_information text"


def test_an_overstated_sentence_is_rewritten_to_what_the_source_says(monkeypatch):
    docs = {'product_information': 'We ship fast. Free shipping with guaranteed Sunday delivery for every order. Bye.'}
    monkeypatch.setattr(setup, 'ask_json', lambda *a, **k: {'fix': {'product_information': [
        {'sentence': 'Free shipping with guaranteed Sunday delivery for every order.',
         'rewrite': 'Free shipping, with Sunday delivery available.'}]}})
    out = setup.remove_unsupported(docs, {})
    assert out['product_information'] == 'We ship fast. Free shipping, with Sunday delivery available. Bye.'
