"""Offline behavior checks: never use the real mailbox or database."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.outreach.sales_automation_service import (
    SalesAutomationService, eligible, validate_steps,
)


STEPS = [
    {'subject': 'Hello {first_name}', 'body': 'Can we help {company_name}?', 'delay_days': 0},
    {'subject': 'A useful next step', 'body': 'Let me know if you want details.', 'delay_days': 3},
    {'subject': 'Closing the loop', 'body': 'Reply if you would like to talk.', 'delay_days': 4},
]
CONFIG = {'enabled': True, 'provider': 'gmail', 'campaign_id': 'gmail-followup',
          'sources': ['form'], 'include_qualified': True,
          'enabled_at': '2026-09-01T00:00:00+00:00'}
LEAD = {'id': 'lead', 'company_id': 'company', 'name': 'Priya Rao',
        'email': 'priya@example.com', 'company_name': 'Acme', 'status': 'new',
        'source': 'form', 'captured_at': '2026-09-02T00:00:00+00:00'}
JOB = {'id': 'job', 'company_id': 'company', 'lead_id': 'lead', 'provider': 'gmail',
       'campaign_id': 'gmail-followup', 'step_index': 0,
       'created_at': '2026-09-02T00:00:00+00:00',
       'settings': {'sender_email': 'sender@example.com', 'account_ref': 'account-1',
                    'steps': STEPS}}


@pytest.fixture
def service():
    svc = SalesAutomationService()
    svc._db = MagicMock()
    query = svc._db.table.return_value
    for name in ('select', 'update', 'eq', 'lt', 'lte', 'order', 'limit', 'upsert'):
        getattr(query, name).return_value = query
    query.execute.return_value = SimpleNamespace(data=[{'id': 'job'}])
    svc._sender = MagicMock()
    svc._sender._integrations.find_by_address.return_value = {
        'status': 'connected', 'account_ref': 'account-1', 'id': 'integration'}
    svc._leads = MagicMock()
    svc._leads.find_one.return_value = deepcopy(LEAD)
    svc.find_one = MagicMock(return_value=deepcopy(CONFIG))
    return svc


@pytest.mark.parametrize('patch_data', [
    {'do_not_contact': True}, {'email_verified': False}, {'status': 'replied'},
    {'status': 'lost'}, {'status': 'won'}, {'status': 'disqualified'},
    {'email': 'bad@example.com\r\nBcc: other@example.com'},
    {'captured_at': '2026-08-01T00:00:00Z'}, {'source': 'agent'},
])
def test_ineligible_leads(patch_data):
    assert not eligible({**LEAD, **patch_data}, CONFIG)


def test_qualified_leads_require_verification():
    assert not eligible({**LEAD, 'status': 'qualified'}, CONFIG)
    assert eligible({**LEAD, 'status': 'qualified', 'email_verified': True}, CONFIG)
    assert eligible(LEAD, CONFIG)


@pytest.mark.parametrize('field,value', [('body', '{name.__class__}'),
                                       ('subject', 'Hello\nBcc: bad'),
                                       ('delay_days', True), ('delay_days', -1)])
def test_invalid_message_steps(field, value):
    steps = deepcopy(STEPS)
    steps[0][field] = value
    with pytest.raises(ValueError):
        validate_steps(steps)


def test_different_timezone_is_compared_as_time():
    assert not eligible({**LEAD, 'captured_at': '2026-09-01T01:00:00+05:30'}, CONFIG)


@pytest.mark.parametrize('previous', [None, CONFIG])
def test_enable_cutoff_uses_database_clock_and_preserves_existing_cutoff(service, monkeypatch, previous):
    from app.services.outreach import sales_automation_service as module
    monkeypatch.setattr(module, 'is_provider_connected', lambda *args: True)
    service.find_one.return_value = previous
    service.configure('company', {'enabled': True, 'provider': 'gmail',
        'sender_email': 'sender@example.com', 'steps': STEPS})
    record = service._db.table.return_value.upsert.call_args.args[0]
    if previous:
        assert record['enabled_at'] == previous['enabled_at']
    else:
        assert 'enabled_at' not in record


def gmail_call(service, responses, job=None):
    client = MagicMock()
    client.execute = AsyncMock(side_effect=responses)
    with patch('app.services.integrations.integration_action_service.IntegrationActionService', return_value=client), \
         patch('app.repositories.conversation_repository.ConversationRepository'), \
         patch('app.repositories.conversation_repository.MessageRepository'):
        outcome = asyncio.run(service._send_gmail(deepcopy(job or JOB), deepcopy(LEAD)))
    return outcome, client


def test_send_personalizes_and_schedules_from_actual_send(service):
    outcome, client = gmail_call(service, [
        {'success': True, 'data': {'messages': []}}, {'success': True}])
    assert outcome == 'sent'
    sent = client.execute.call_args_list[1]
    assert sent.args[3]['to'] == 'priya@example.com'
    assert sent.args[3]['subject'] == 'Hello Priya'
    assert sent.args[3]['body'] == 'Can we help Acme?'
    assert sent.kwargs['account_ref'] == 'account-1'
    patches = [c.args[0] for c in service._db.table.return_value.update.call_args_list]
    assert patches[-1]['step_index'] == 1
    assert patches[-1]['status'] == 'pending'
    from datetime import datetime, timedelta
    assert (datetime.fromisoformat(patches[-1]['next_send_at'])
            - datetime.fromisoformat(patches[-1]['first_sent_at'])) == timedelta(days=3)


@pytest.mark.parametrize('response,expected', [
    ({'success': True, 'data': {'messages': [{'id': 'reply'}]}}, 'skipped'),
    ({'success': False, 'error': 'offline'}, 'paused'),
    ({'success': True, 'data': {}}, 'paused'),
])
def test_reply_or_unreadable_mailbox_never_sends(service, response, expected):
    outcome, client = gmail_call(service, [response])
    assert outcome == expected
    assert client.execute.call_count == 1


def test_lost_claim_never_sends(service):
    service._db.table.return_value.execute.return_value.data = []
    outcome, client = gmail_call(service, [{'success': True, 'data': {'messages': []}}])
    assert outcome == 'skipped'
    assert client.execute.call_count == 1


def test_ambiguous_send_is_not_automatically_retried(service):
    outcome, client = gmail_call(service, [
        {'success': True, 'data': {'messages': []}}, TimeoutError('timeout')])
    assert outcome == 'needs_review'
    assert service._db.table.return_value.update.call_args.args[0]['status'] == 'needs_review'


def test_successful_delivery_survives_failed_secondary_tracking(service):
    service._leads.update.side_effect = RuntimeError('tracking offline')
    outcome, client = gmail_call(service, [
        {'success': True, 'data': {'messages': []}}, {'success': True}])
    assert outcome == 'sent' and client.execute.call_count == 2
    patches = [call.args[0] for call in service._db.table.return_value.update.call_args_list]
    assert any(p.get('first_sent_at') and p.get('step_index') == 1 for p in patches)
    assert patches[-1]['last_error'].startswith('Sent; tracking incomplete:')
    assert not any(p.get('status') == 'needs_review' for p in patches)


def test_final_message_completes_sequence(service):
    outcome, _ = gmail_call(service, [
        {'success': True, 'data': {'resultSizeEstimate': 0}}, {'success': True}],
        {**JOB, 'step_index': 2})
    assert outcome == 'sent'
    assert service._db.table.return_value.update.call_args.args[0]['status'] == 'completed'


def test_wrong_or_disconnected_account_never_sends(service):
    service._sender._integrations.find_by_address.return_value = None
    outcome, client = gmail_call(service, [])
    assert outcome == 'paused'
    client.execute.assert_not_called()


def test_paused_configuration_never_sends(service):
    service.find_one.return_value = {**CONFIG, 'enabled': False}
    service._send_gmail = AsyncMock()
    assert asyncio.run(service._enroll(JOB)) == 'paused'
    service._send_gmail.assert_not_called()


def test_contacted_lead_can_receive_its_own_followup(service):
    service._leads.find_one.return_value = {**LEAD, 'status': 'contacted'}
    service._send_gmail = AsyncMock(return_value='sent')
    with patch('app.services.outreach.sales_automation_service.is_provider_connected', return_value=True):
        assert asyncio.run(service._enroll({**JOB, 'first_sent_at': JOB['created_at']})) == 'sent'


def test_reply_stage_stops_followup(service):
    service._leads.find_one.return_value = {**LEAD, 'status': 'replied'}
    service._send_gmail = AsyncMock()
    assert asyncio.run(service._enroll({**JOB, 'first_sent_at': JOB['created_at']})) == 'skipped'
    service._send_gmail.assert_not_called()


def test_settings_cannot_choose_unconnected_sender(service):
    service._sender._integrations.find_by_address.return_value = None
    with patch('app.services.outreach.sales_automation_service.is_provider_connected', return_value=True):
        with pytest.raises(ValueError, match='named Gmail'):
            service.configure('company', {'enabled': True, 'provider': 'gmail',
                                         'sender_email': 'wrong@example.com', 'steps': STEPS})


def test_opt_out_is_recorded_and_stops_sending(service):
    outcome, client = gmail_call(service, [{'success': True, 'data': {'messages': [{
        'id': 'response', 'sender': 'Priya <priya@example.com>',
        'subject': 'Re: Hello', 'messageText': 'Please unsubscribe me.',
    }]}}])
    assert outcome == 'skipped'
    assert client.execute.call_count == 1
    service._leads.mark_do_not_contact.assert_called_once()
    assert service._leads.advance_stage.call_args.args[2] == 'replied'


def test_bounce_marks_address_undeliverable(service):
    outcome, _ = gmail_call(service, [{'success': True, 'data': {'messages': [{
        'id': 'bounce', 'sender': 'mailer-daemon@googlemail.com',
    }]}}])
    assert outcome == 'skipped'
    assert service._leads.update.call_args.args[2] == {'email_verified': False}


def test_event_failure_retries_only_up_to_limit():
    from app.services.outreach.sales_event_worker import SalesEventWorker
    worker = SalesEventWorker()
    worker._events = MagicMock()
    worker._events.pending.return_value = [{'id': 'event', 'attempts': 0}]
    worker._handle = MagicMock(side_effect=RuntimeError('temporary'))
    worker.run_once()
    assert worker._events.finish.call_args.kwargs['status'] == 'pending'
    worker._events.pending.return_value = [{'id': 'event', 'attempts': 4}]
    worker.run_once()
    assert worker._events.finish.call_args.kwargs['status'] == 'failed'


def test_event_with_failed_claim_is_not_processed():
    from app.services.outreach.sales_event_worker import SalesEventWorker
    worker = SalesEventWorker()
    worker._events = MagicMock()
    worker._events.pending.return_value = [{'id': 'event', 'attempts': 0}]
    worker._events.claim.return_value = False
    worker._handle = MagicMock()
    worker.run_once()
    worker._handle.assert_not_called()
