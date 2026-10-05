"""A lead that carries its own history.

build_lead_list researched fifty companies, published a spreadsheet and forgot them, so
nothing could answer the only question a founder asks about a pipeline: of the leads we
found last week, how many were emailed, how many replied, how many have a meeting.
"""

from app.repositories.lead_repository import LeadRepository, STAGE_ORDER, _domain_of
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest


def test_a_company_is_recognised_by_its_domain_not_its_name():
    """A researched lead deliberately has no email - naming a person we have not found is
    the fabrication this system exists to avoid - so the company itself is the identity. A
    name is not one: "Acme", "Acme Ltd" and "ACME Trailers" are three strings, one business."""
    for value in ("https://www.Acme.com/about", "acme.com", "ACME.COM/", "jo@acme.com",
                  "http://acme.com?utm=x"):
        assert _domain_of(value) == "acme.com", value
    assert _domain_of("") is None
    assert _domain_of(None) is None


def test_a_lead_cannot_skip_a_stage_that_never_happened():
    """Marking someone `proposal` who was never contacted produces a funnel that reads
    beautifully and describes nothing - and the report built on it cannot be corrected,
    because nobody can see which number is wrong."""
    refuse = LeadRepository.stage_refusal
    assert refuse("researched", "qualified") is None
    assert refuse("contacted", "replied") is None

    why = refuse("researched", "proposal")
    assert why and "qualified then contacted then replied then meeting" in why
    assert refuse("qualified", "won")


def test_a_lead_can_die_at_any_stage_and_fall_backwards():
    """People say no at every stage, and deals do go cold - a meeting cancels, a reply never
    lands. Only jumping FORWARD past something that did not happen is a lie."""
    refuse = LeadRepository.stage_refusal
    for stage in ("researched", "qualified", "contacted", "replied", "meeting", "proposal"):
        assert refuse(stage, "disqualified") is None, stage
        assert refuse(stage, "lost") is None, stage
    assert refuse("meeting", "replied") is None          # backwards is allowed
    assert refuse("proposal", "contacted") is None


def test_reviving_a_dead_lead_starts_it_over():
    """A lead marked lost and then worked again has not quietly retained its old progress."""
    assert LeadRepository.stage_refusal("lost", "qualified") is None
    assert LeadRepository.stage_refusal("lost", "contacted")   # not straight back in


def test_inbound_and_outbound_leads_start_at_the_same_place():
    """A form fill and a researched company are both "we know about them, nobody has
    qualified them" - so they compare, and a funnel can count them together."""
    assert STAGE_ORDER["new"] == STAGE_ORDER["researched"]
    assert LeadRepository.stage_refusal("new", "qualified") is None


def test_an_unknown_stage_is_refused_rather_than_written():
    assert LeadRepository.stage_refusal("contacted", "nurturing")


def test_the_researcher_reports_what_it_could_not_save():
    """A write that failed silently looks exactly like one that worked, and the founder would
    go on believing these leads are being tracked."""
    import inspect

    from app.agents.sales.sdr import SalesDevelopmentRep

    src = inspect.getsource(SalesDevelopmentRep._build_lead_list)
    assert "upsert_researched" in src
    assert '"new_leads"' in src and '"already_known"' in src
    assert "could NOT be" in src


@pytest.mark.parametrize('proof', [[], [{'id': 'draft', 'sent_at': None}],
                                  [{'id': 'sent', 'sent_at': '2026-10-05T04:00:00Z'}]])
def test_contact_without_qualification_requires_tenant_scoped_delivery_proof(proof):
    repo = LeadRepository.__new__(LeadRepository)
    repo._table = 'leads'
    repo._db = MagicMock()
    query = repo._db.table.return_value
    for name in ('select', 'eq', 'limit'):
        getattr(query, name).return_value = query
    query.execute.side_effect = [SimpleNamespace(data=[{'id': 'lead', 'status': 'new'}]),
                                 SimpleNamespace(data=proof)]
    repo.update = MagicMock(return_value={'id': 'lead'})
    result = repo.advance_stage('lead', 'tenant', 'contacted', delivery_message_id='sent')
    if proof and proof[0]['sent_at']:
        assert result['ok']
        entry = repo.update.call_args.args[2]['pipeline'][0]
        assert entry['stage'] == 'contacted' and entry['qualification_pending']
        assert entry['delivery_message_id'] == 'sent'
    else:
        assert not result['ok']
        repo.update.assert_not_called()
    assert ('company_id', 'tenant') in [c.args for c in query.eq.call_args_list]
    assert ('lead_id', 'lead') in [c.args for c in query.eq.call_args_list]
    assert ('direction', 'outbound') in [c.args for c in query.eq.call_args_list]
