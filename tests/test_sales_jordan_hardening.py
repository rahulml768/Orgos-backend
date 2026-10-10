import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.sales.sdr import SalesDevelopmentRep, _verdict
from app.services.outreach.prospect_enrichment_service import ProspectEnrichmentService


def jordan(rows):
    agent = SalesDevelopmentRep.__new__(SalesDevelopmentRep)
    agent.company_id = 'test-company'
    agent.node = {'role': agent.ROLE}
    agent._llm_json_ctx = MagicMock(return_value={'qualified': rows})
    agent._publish_table = MagicMock()
    agent._auto_save = MagicMock()
    return agent


def score(**kw):
    return {'lead': 'Acme', 'fit': 4, 'urgency': 4, 'authority': 4,
            'budget_signal': 4, 'unknown': [], **kw}


@pytest.mark.parametrize('row', [
    {'lead': 'Acme'}, score(fit=None, urgency=None, authority=None, budget_signal=None),
    score(fit=True, urgency=True, authority=True, budget_signal=True),
    score(unknown='fit,urgency,authority,budget_signal'),
    score(fit=99, urgency=99, authority=99, budget_signal=99),
])
def test_missing_or_malformed_scores_do_not_qualify(row):
    result, _ = jordan([row])._qualify_leads({'leads': 'Acme: unknown buyer, needs research'})
    assert result['qualified_count'] == 0
    assert result['needs_research'] == 1
    assert 'before passing this lead to outreach' in result['top'][0]['next_action']


def test_unknown_dimensions_get_full_optimistic_bound():
    assert _verdict({'fit': 5, 'urgency': 1, 'authority': 3, 'budget_signal': 3},
                    {'urgency', 'authority', 'budget_signal'})[0] == 'needs_research'
    assert _verdict({'fit': 1, 'urgency': 1, 'authority': 1, 'budget_signal': 3},
                    {'budget_signal'})[0] == 'disqualified'


def test_qualified_count_excludes_rejected_and_uncertain_rows():
    rows = [score(), score(lead='No fit', fit=1, urgency=1, authority=1, budget_signal=1),
            {'lead': 'Unknown'}, None, 'bad output']
    result, _ = jordan(rows)._qualify_leads({'leads': 'Acme, No fit, Unknown'})
    assert (result['scored_count'], result['qualified_count'], result['disqualified_count'],
            result['needs_research']) == (3, 1, 1, 1)


def test_ambiguous_company_names_require_lead_id():
    agent = jordan([])
    stored = [{'id': 'one', 'company_name': 'Acme'}, {'id': 'two', 'company_name': 'Acme'}]
    with patch('app.repositories.lead_repository.LeadRepository') as repo:
        repo.return_value.advance_stage.return_value = {'ok': True}
        assert agent._write_back_scores(stored, [score(verdict='qualified')]) == (0, 0, 0)
        result = agent._write_back_scores(stored, [score(lead_id='one', verdict='qualified')])
        assert result == (1, 1, 0)
        assert repo.return_value.update.call_args.args[0] == 'one'


def test_failed_score_save_does_not_advance_lead():
    with patch('app.repositories.lead_repository.LeadRepository') as repo:
        repo.return_value.update.return_value = None
        assert jordan([])._write_back_scores([{'id': 'one', 'company_name': 'Acme'}],
                                               [score(verdict='qualified')]) == (0, 0, 0)
        repo.return_value.advance_stage.assert_not_called()


def test_disqualification_is_not_counted_as_moved_to_qualified():
    with patch('app.repositories.lead_repository.LeadRepository') as repo:
        repo.return_value.advance_stage.return_value = {'ok': True}
        assert jordan([])._write_back_scores([{'id': 'one', 'company_name': 'Acme'}],
                                               [score(verdict='disqualified')]) == (1, 0, 0)


def test_qualification_keeps_the_directors_saved_work_handoff():
    work = {'state': 'contact_missing', 'owner': 'sales_development_rep',
            'next_review_at': '2026-10-06T05:00:00+00:00'}
    with patch('app.repositories.lead_repository.LeadRepository') as repo:
        repo.return_value.advance_stage.return_value = {'ok': True}
        jordan([])._write_back_scores(
            [{'id': 'one', 'company_name': 'Acme', 'qualification': {'sales_work': work}}],
            [score(verdict='qualified')])
        assert repo.return_value.update.call_args.args[2]['qualification']['sales_work'] == work


@pytest.mark.parametrize('status,verified', [('valid', True), ('invalid', False),
                                          ('accept_all', None), ('unknown', None), ('', None)])
def test_verification_keeps_unknown_separate_from_invalid(status, verified):
    with patch('app.services.outreach.prospect_enrichment_service.is_provider_connected', return_value=True), \
         patch('app.services.integrations.integration_action_service.IntegrationActionService') as actions:
        actions.return_value.execute = AsyncMock(return_value={'success': True, 'data': {'data': {'status': status}}})
        out = asyncio.run(ProspectEnrichmentService().verify_email('company', 'person@example.com'))
        assert out['verified'] is verified
        assert out['checked'] is (verified is not None)


def test_contact_search_skips_locked_and_invalid_candidates():
    agent = jordan([])
    with patch('app.repositories.lead_repository.LeadRepository') as repo, \
         patch('app.services.outreach.prospect_enrichment_service.ProspectEnrichmentService') as service:
        repo.return_value.list_for_company.return_value = [
            {'id': 'one', 'company_name': 'Acme', 'status': 'qualified'}]
        svc = service.return_value
        svc.available_provider.return_value = 'apollo'
        svc.find_contacts = AsyncMock(return_value={'success': True, 'provider': 'apollo', 'contacts': [
            {'name': 'Locked', 'email': ''}, {'email': 'bad@example.com'},
            {'name': 'Buyer', 'email': 'buyer@example.com'}]})
        svc.verify_email = AsyncMock(side_effect=[{'checked': True, 'verified': False},
                                                  {'checked': True, 'verified': True}])
        svc.attach_to_lead.return_value = {'ok': True}
        result, _ = agent._find_contacts({})
        assert result['attached'] == 1
        call = svc.attach_to_lead.call_args.kwargs
        assert call['contact']['email'] == 'buyer@example.com'
        assert call['lead_id'] == 'one'


@pytest.mark.parametrize('lead', [{'id': 'one', 'do_not_contact': True},
                                  {'id': 'one', 'status': 'contacted'},
                                  {'id': 'one', 'email': 'existing@example.com'}])
def test_enrichment_does_not_overwrite_suppressed_or_existing_contact(lead):
    svc = ProspectEnrichmentService()
    svc._leads = MagicMock()
    svc._leads.find_one.return_value = lead
    result = svc.attach_to_lead('company', domain='', contact={'email': 'new@example.com'},
                                provider='apollo', lead_id='one')
    assert not result['ok']
    svc._leads.update.assert_not_called()


def test_hunter_accepts_wrapped_and_unwrapped_response():
    payload = {'emails': [{'value': 'buyer@example.com', 'first_name': 'Buyer'}]}
    assert ProspectEnrichmentService._people_from_hunter(payload) == \
        ProspectEnrichmentService._people_from_hunter({'data': payload})


def test_real_empty_lead_extraction_is_distinct_from_a_broken_model_response():
    agent = SalesDevelopmentRep.__new__(SalesDevelopmentRep)
    agent.web_research = MagicMock(return_value='Evidence names suppliers, but no buyer companies.')
    plan = {'signals': ['hiring its first marketer'], 'buyer_role': 'founder',
            'searches': [{'words': 'startup hiring first marketing manager', 'phrase': ''},
                         {'words': 'seed round announcement', 'phrase': 'B2B'}]}
    agent._llm_json_ctx = MagicMock(side_effect=[plan, {'leads': []}])
    result, _ = agent._build_lead_list({'segment': 'B2B SaaS companies', 'count': 3})
    assert result['success'] and result['lead_count'] == 0
    assert 'No leads were invented' in result['note']
    assert agent.web_research.call_args.kwargs['factual'] is True
    # Where to look comes from the plan, assembled into working queries - not from a list
    # of categories in code.
    queries = agent.web_research.call_args.args[0]
    assert queries == ['startup hiring first marketing manager', 'seed round announcement "B2B"']
    agent._llm_json_ctx = MagicMock(side_effect=[plan, {}])
    result, _ = agent._build_lead_list({'segment': 'B2B SaaS companies', 'count': 3})
    assert not result.get('success') and result['error']


def test_a_refused_search_account_is_a_failure_with_its_reason_not_no_matches():
    agent = SalesDevelopmentRep.__new__(SalesDevelopmentRep)
    agent.web_research = MagicMock(return_value='### q\nWeb search is unavailable right now')
    agent._llm_json_ctx = MagicMock(side_effect=[{'searches': [{'words': 'x', 'phrase': ''}]},
                                                 {'leads': []}])
    with patch('app.core.tavily_client.unavailable_reason',
               return_value='Web search is unavailable right now - usage limit'):
        result, _ = agent._build_lead_list({'segment': 'B2B SaaS companies', 'count': 3})
    assert not result['success'] and 'usage limit' in result['error']
    assert agent._llm_json_ctx.call_count == 1      # no lead extraction over a dead search


def test_domain_resolution_includes_business_descriptions_for_shared_names():
    agent = SalesDevelopmentRep.__new__(SalesDevelopmentRep)
    agent.company_id = 'test-company'
    agent._search = MagicMock()
    agent._search.search.return_value = {'items': [{'url': 'https://outshineofficial.com',
        'title': 'Outshine - Rock Band', 'content': 'Albums, music videos and tour dates.'}]}
    agent._llm_json_ctx = MagicMock(return_value={'domains': [{'company': 'Outshine', 'domain': None}]})
    leads = [{'company': 'Outshine', 'why_fit': 'Named in a B2B SaaS founder list'}]
    assert agent._resolve_domains(leads, segment='B2B SaaS companies') == (0, 1)
    context = agent._llm_json_ctx.call_args.args[1]
    assert 'Rock Band' in context and 'tour dates' in context
    assert not leads[0].get('domain')
