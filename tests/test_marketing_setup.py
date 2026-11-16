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
    # Public knowledge is a model call of its own; these companies are not ones it knows.
    monkeypatch.setattr('app.services.departments.public_knowledge.company_profile', lambda *a, **k: {})
    monkeypatch.setattr('app.services.departments.public_knowledge.rival_profiles', lambda *a, **k: [])
    # The full strategy is a model call of its own; the documents these tests check stand without it.
    monkeypatch.setattr('app.services.departments.strategy_document.write', lambda *a, **kw: '')
    # The site's search data is read over the network.
    monkeypatch.setattr('app.services.departments.site_seo.gather', lambda *a, **k: {})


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
    # The sentence goes whole; an ask in the middle of a paragraph reads as a broken sentence.
    assert out['brand_voice'] == 'Tone is calm. Short words.'


def test_an_unsupported_part_of_a_bullet_takes_its_sentence_not_the_bullet(monkeypatch):
    doc = {'competitor_analysis': (
        '## Rival (rival.example)\n'
        '- **Where we differ**: They lead with comfort. They sell a waterproof line nobody has seen.\n'
        '- They guarantee next-day delivery everywhere.\n'
        '## How we stand apart\n'
        '- We ship every order the same day for free.\n'
        '## Roadmap\n### Week 1\n- Plan the posts - Quinn\n')}
    monkeypatch.setattr(setup, 'ask_json', lambda *a, **k: {'claims': [
        {'text': 'a waterproof line nobody has seen', 'verdict': 'not_in_source', 'kind': 'hard', 'rewrite': ''},
        {'text': 'They guarantee next-day delivery everywhere.', 'verdict': 'not_in_source', 'kind': 'hard', 'rewrite': ''},
        {'text': 'We ship every order the same day for free.', 'verdict': 'not_in_source', 'kind': 'hard', 'rewrite': ''}]})
    out = setup.remove_unsupported(doc, {})['competitor_analysis']
    assert '- **Where we differ**: They lead with comfort.\n' in out
    assert 'next-day' not in out and 'same day' not in out
    assert out.count('Needs your input') == 1
    assert '## How we stand apart\n_Needs your input: not recorded yet._\n## Roadmap\n### Week 1' in out


def test_a_name_no_source_carries_is_pointed_out_to_the_checker(monkeypatch):
    seen = []
    monkeypatch.setattr(setup, 'ask_json', lambda p, t=6000: seen.append(p) or {'claims': []})
    setup.remove_unsupported({'product_information': 'Shoes with ACME-TEX and Zoom-Foam soles.'},
                             {'site_facts': 'Shoes with Zoom-Foam soles.'})
    assert 'These names appear in no source: ACME-TEX.' in seen[0]


def test_a_broken_checker_leaves_the_documents_untouched(monkeypatch):
    docs = {'brand_voice': 'Tone is calm and clear for everyone reading.'}
    def boom(*a, **k): raise RuntimeError('model down')
    monkeypatch.setattr(setup, 'ask_json', boom)
    assert setup.remove_unsupported(docs, {}) == docs


def test_an_overlong_first_answer_gets_a_second_try_that_says_why(monkeypatch):
    seen = []
    def fake(prompt, tokens=6000):
        if 'DOCUMENT TO WRITE: brand_voice' in prompt:
            seen.append(prompt)
            return {'markdown': 'x' * (setup.DOC_CHARS + setup._OVER_BY + 1) if len(seen) == 1 else '# Brand Voice\nReadable.'}
        return {'markdown': 'Readable content for this document.'}
    monkeypatch.setattr(setup, 'ask_json', fake)
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: c)
    docs = setup.write_documents({'company': {'website': 'https://our.example'}}, [], None)
    assert len(docs) == 5 and 'REJECTED' in seen[1] and f'over {setup.DOC_CHARS}' in seen[1]
    assert next(d for d in docs if d['document_key'] == 'brand_voice')['content'] == '# Brand Voice\nReadable.'


def test_a_first_answer_a_little_over_is_kept_rather_than_paid_for_twice(monkeypatch):
    asked = []
    monkeypatch.setattr(setup, 'ask_json', lambda p, t=6000: asked.append(p) or {'markdown': 'x' * (setup.DOC_CHARS + 500)})
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: c)
    docs = setup.write_documents({'company': {'website': 'https://our.example'}}, [], None, keys=['brand_voice'])
    assert len(asked) == 1 and len(docs[0]['content']) == setup.DOC_CHARS + 500


def test_the_company_name_keeps_its_apostrophe():
    fix = setup.possessive_name
    assert fix('Proof of Client Co unified work and Client Cos unified workspace.', 'Client Co', 'Client Co sells') \
        == "Proof of Client Co unified work and Client Co's unified workspace."
    assert fix("Client Co's plan and Client Co’s plan.", 'Client Co', '') == "Client Co's plan and Client Co’s plan."
    # A name the sources do write with an "s", or one that already ends in "s", is left alone.
    assert fix('Client Cos plans', 'Client Co', 'All Client Cos plans') == 'Client Cos plans'
    assert fix('Fleetfoots run', 'Fleetfoots', '') == 'Fleetfoots run'


def test_each_document_is_written_on_its_own_with_its_own_brief(monkeypatch):
    asked = []
    monkeypatch.setattr(setup, 'ask_json', lambda p, t=6000: asked.append(p) or {'markdown': '# Doc\nText.'})
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: c)
    setup.write_documents({'company': {'website': 'https://our.example'}}, [], None)
    keys = sorted(p.split('DOCUMENT TO WRITE: ')[1].split('.')[0] for p in asked)
    assert keys == sorted(setup.DOCUMENTS)
    brand = next(p for p in asked if 'DOCUMENT TO WRITE: brand_voice' in p)
    assert '## Sample posts' in brand and 'Positioning map' not in brand


def test_a_long_document_is_checked_section_by_section_and_put_back_whole(monkeypatch):
    doc = '# Title\nIntro.\n' + ''.join(f'## Part {i}\n' + 'word ' * 900 + '\n' for i in range(4))
    assert ''.join(setup._sections(doc)) == doc and len(setup._sections(doc)) > 1
    checked = []
    monkeypatch.setattr(setup, '_check_one', lambda c, e, n='': checked.append(c) or c)
    assert setup.remove_unsupported({'brand_voice': doc}, {}) == {'brand_voice': doc}
    assert len(checked) == len(setup._sections(doc)) and all(len(c['brand_voice']) <= setup._CHECK_CHARS for c in checked)


def test_each_part_is_checked_against_only_the_rivals_it_names(monkeypatch):
    rivals = [{'name': 'Kickline', 'url': 'https://kickline.example', 'page_excerpt': 'K page'},
              {'name': 'Fleetfoot', 'url': 'https://fleetfoot.example', 'page_excerpt': 'F page'},
              {'earlier_discovery': [{'name': 'Oldco', 'url': 'https://oldco.example'}]}]
    ev = {'recorded': {'site_facts': 'Our facts.'}, 'discovered': rivals}
    only_k = setup._evidence_for('## Kickline (kickline.example)\n- They sell boots.', ev)
    assert [r['name'] for r in only_k['discovered']] == ['Kickline'] and only_k['recorded'] == ev['recorded']
    assert setup._evidence_for('## Tone\n- Calm and clear.', ev)['discovered'] == []
    assert setup._evidence_for('Oldco and fleetfoot', ev)['discovered'] == [rivals[1], {'earlier_discovery': [rivals[2]['earlier_discovery'][0]]}]


def test_the_shared_evidence_comes_before_the_documents_own_brief(monkeypatch):
    asked = []
    monkeypatch.setattr(setup, 'ask_json', lambda p, t=6000: asked.append(p) or {'markdown': '# Doc\nText.'})
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: c)
    setup.write_documents({'site_facts': 'Facts.'}, [], None)
    heads = {p.split('DOCUMENT TO WRITE:')[0] for p in asked}
    assert len(asked) == 5 and len(heads) == 1 and 'EVIDENCE:' in heads.pop()


def test_the_content_strategy_reads_the_strategy_and_the_site_search_data(monkeypatch):
    asked, checked = [], {}
    monkeypatch.setattr(setup, 'ask_json', lambda p, t=6000: asked.append(p) or {'markdown': '# Content Strategy\nText.'})
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e: checked.update(e) or c)
    seo = {'crawl': {'pages': [{'url': 'https://our.example/pricing', 'title_chars': 23}]}}
    docs = setup.write_documents({'site_facts': 'Facts.', 'company': {'website': 'https://our.example'}}, [], None,
                                 keys=['content_strategy'], after={'marketing_strategy': '## 3. Messaging framework\nPillar A',
                                                                   'site_seo': seo})
    prompt = asked[0]
    # After the shared evidence, so the start of every document's prompt stays the same.
    assert prompt.index('EVIDENCE:') < prompt.index('MARKETING STRATEGY') < prompt.index('SITE_SEO') \
        < prompt.index('DOCUMENT TO WRITE: content_strategy')
    assert 'never restate' in prompt and '"not measured"' in prompt
    # The site's search data is a source the check reads; the strategy is a draft and is not.
    assert checked['site_seo'] == seo and 'Pillar A' not in str(checked)
    assert any(s['kind'] == 'site_seo' for s in docs[0]['sources'])


def test_the_worker_writes_the_strategy_once_with_the_full_writer(monkeypatch):
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.services.company.onboarding_service import OnboardingService
    from app.services.company import growth_plan_service as growth
    from app.services.departments import founder_plan, strategy_document
    updates, asked = [], []
    job = {'company_id': 'a', 'status': 'queued', 'attempts': 0, 'version': 1}
    repo = SimpleNamespace(job=lambda _: job, claim_job=lambda _: dict(job, version=2),
        list=lambda _: [{'document_key': k, 'status': 'draft', 'version': 1} for k in setup.DOCUMENTS],
        prepare=lambda *args: None, progress_job=lambda *args: None,
        replace_draft=lambda *args: updates.append(args[1]), finish_job=lambda *args: None)
    monkeypatch.setattr(setup, 'MarketingFoundationRepository', lambda: repo)
    monkeypatch.setattr(CompanyRepository, 'get_by_id', lambda *a: {'knowledge': 'Recorded facts'})
    monkeypatch.setattr(DepartmentRepository, 'get_by_company', lambda *a: [{'name': 'Marketing', 'status': 'active'}])
    monkeypatch.setattr(setup, 'discover', lambda _: [])
    monkeypatch.setattr(OnboardingService, '_ensure_brand_strategy', lambda *a, **kw: {})
    monkeypatch.setattr(OnboardingService, '_ensure_brand_voice', lambda *a, **kw: {})
    monkeypatch.setattr(growth, 'gather', lambda _: {})
    monkeypatch.setattr(founder_plan, 'thread', lambda _: {'plan': {'weeks': [{'week': 1}]}})

    given = {}

    def write(evidence, candidates, plan, team=None, note='', keys=None, after=None):
        asked.append(list(keys or []))
        given.update(after or {})
        return [{'document_key': k, 'content': f'{k} text', 'sources': []} for k in keys]
    monkeypatch.setattr(setup, 'write_documents', write)
    monkeypatch.setattr(strategy_document, 'write', lambda *a, **kw: '# Full strategy')
    monkeypatch.setattr('app.services.departments.site_seo.gather', lambda *a, **k: {'crawl': {'pages': []}})
    setup.MarketingSetup().run_one('a')
    # The content strategy is written last, from the strategy, so it can build on it instead of repeating it.
    assert asked == [['product_information', 'competitor_analysis', 'brand_voice'], ['content_strategy']]
    assert given == {'marketing_strategy': '# Full strategy', 'site_seo': {'crawl': {'pages': []}}}
    assert next(d for d in updates if d['document_key'] == 'marketing_strategy')['content'] == '# Full strategy'
    assert len(updates) == 5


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
