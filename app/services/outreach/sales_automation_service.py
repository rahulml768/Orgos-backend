"""Durable Jordan handoff to a configured email/follow-up campaign."""
from __future__ import annotations

import asyncio
import re
from string import Formatter
from datetime import datetime, timedelta, timezone

from app.db.base_repository import BaseRepository
from app.repositories.lead_repository import LeadRepository
from app.services.outreach.outreach_send_service import OutreachSendService
from app.utils.provider_utils import is_provider_connected
from app.core.logger import get_logger

log = get_logger(__name__)


def eligible(lead: dict, config: dict) -> bool:
    email = str(lead.get('email') or '').strip()
    if (not config.get('enabled') or lead.get('do_not_contact')
            or lead.get('email_verified') is False
            or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", email)):
        return False
    if lead.get('status') == 'qualified':
        return bool(config.get('include_qualified') and lead.get('email_verified') is True)
    try:
        captured = datetime.fromisoformat(lead['captured_at'].replace('Z', '+00:00'))
        enabled = datetime.fromisoformat(config['enabled_at'].replace('Z', '+00:00'))
        recent = captured >= enabled
    except (KeyError, TypeError, ValueError):
        recent = False
    return lead.get('status') == 'new' and lead.get('source') in config.get('sources', []) and recent


class SalesAutomationService(BaseRepository):
    def __init__(self):
        super().__init__('sales_automation')
        self._sender = OutreachSendService()
        self._leads = LeadRepository()

    def status(self, company_id: str) -> dict:
        config = self.find_one(company_id=company_id)
        company = (self._db.table('companies').select('guardrails')
                   .eq('id', company_id).limit(1).execute()).data or []
        policy = ((company[0].get('guardrails') or {}).get('sales_delivery') or {}) if company else {}
        jobs = (self._db.table('sales_enrollments').select('*')
                .eq('company_id', company_id).order('created_at', desc=True)
                .limit(100).execute()).data or []
        return {'config': config, 'enrollments': jobs, 'direct_delivery': policy,
                'inbound_enabled': bool((config or {}).get('enabled')),
                'direct_enabled': policy.get('enabled') is True,
                'sequence_owner': (config or {}).get('provider'),
                'message': 'Enrolled means accepted into the campaign, not email delivered.'}

    def configure(self, company_id: str, data: dict) -> dict:
        if not isinstance(data.get('enabled'), bool):
            raise ValueError('enabled must be true or false')
        if not data['enabled']:
            # Pause both entry points. Preserve the sender, caps and all other policies.
            company = (self._db.table('companies').select('guardrails')
                       .eq('id', company_id).limit(1).execute()).data or []
            if not company:
                raise RuntimeError('Cannot pause Sales: company policy could not be read')
            guardrails = dict(company[0].get('guardrails') or {})
            policy = {**(guardrails.get('sales_delivery') or {}), 'enabled': False}
            guardrails['sales_delivery'] = policy
            saved = (self._db.table('companies').update({'guardrails': guardrails})
                     .eq('id', company_id).execute()).data or []
            if not saved:
                raise RuntimeError('Could not pause Sales direct delivery')
            rows = (self._db.table(self._table).update({'enabled': False})
                    .eq('company_id', company_id).execute()).data or []
            return {'enabled': False, 'config': rows[0] if rows else None,
                    'direct_delivery': policy,
                    'message': 'Sales direct delivery and Orgos campaign sending are paused. '
                               'Pause external provider sequences in that email platform too.'}
        provider = str(data.get('provider') or '').strip().lower()
        campaign = str(data.get('campaign_id') or '').strip()
        if provider == 'gmail':
            campaign = campaign or 'gmail-followup'
        if provider not in ('gmail', 'instantly', 'lemlist', 'reply_io', 'apollo') or not campaign:
            raise ValueError('A supported provider and campaign_id are required')
        if provider != 'gmail' and data.get('campaign_ready') is not True:
            raise ValueError('Confirm campaign_ready after setting up email steps, timing, '
                             'unsubscribe handling and stop-on-reply in the provider')
        if not is_provider_connected(self._sender._integrations, company_id, provider):
            raise ValueError(f'{provider} is not connected')
        steps, sender, account_ref = [], None, None
        if provider == 'gmail':
            sender = str(data.get('sender_email') or '').strip().lower()
            account = self._sender._integrations.find_by_address(company_id, 'gmail', sender)
            if not account or account.get('status') != 'connected':
                raise ValueError('Connect the named Gmail sending account first')
            account_ref = account.get('account_ref') or ''
            steps = validate_steps(data.get('steps'))
        sources = data.get('sources', ['form', 'manual', 'social'])
        if (not isinstance(sources, list) or any(s not in ('form', 'manual', 'social')
                                                for s in sources)):
            raise ValueError('sources must contain only form, manual or social')
        include = data.get('include_qualified', True)
        if not isinstance(include, bool):
            raise ValueError('include_qualified must be true or false')
        previous = self.find_one(company_id=company_id) or {}
        record = {'company_id': company_id, 'enabled': True, 'provider': provider,
                  'campaign_id': campaign, 'sources': sources, 'include_qualified': include,
                  'sender_email': sender, 'account_ref': account_ref, 'steps': steps}
        # Lead capture uses the database clock. Let the same clock set the initial
        # cutoff; a worker clock a few seconds ahead otherwise drops fresh inbound leads.
        if previous.get('enabled_at'):
            record['enabled_at'] = previous['enabled_at']
        rows = self._db.table(self._table).upsert(record).execute().data or []
        if not rows:
            raise RuntimeError('Could not save sales automation')
        return rows[0]

    def _finish(self, job: dict, status: str, error: str | None = None):
        self._db.table('sales_enrollments').update({
            'status': status, 'last_error': error,
            'updated_at': datetime.now(timezone.utc).isoformat(),
        }).eq('id', job['id']).eq('company_id', job['company_id']).execute()

    def _defer(self, job: dict, reason: str):
        now = datetime.now(timezone.utc)
        self._db.table('sales_enrollments').update({
            'last_error': reason[:300], 'updated_at': now.isoformat(),
            'next_send_at': (now + timedelta(minutes=30)).isoformat(),
        }).eq('id', job['id']).eq('company_id', job['company_id']).eq('status', 'pending') \
            .eq('step_index', job.get('step_index', 0)).execute()

    async def _enroll(self, job: dict) -> str:
        cid = job['company_id']
        config = self.find_one(company_id=cid) or {}
        lead = self._leads.find_one(id=job['lead_id'], company_id=cid) or {}
        if not config.get('enabled'):
            return 'paused'
        if config.get('provider') != job['provider'] or config.get('campaign_id') != job['campaign_id']:
            self._finish(job, 'needs_review', 'Automation campaign changed; review this enrollment')
            return 'needs_review'
        check_lead = dict(lead)
        if job.get('first_sent_at') and lead.get('status') == 'contacted':
            check_lead.update(status='qualified', email_verified=True)
            # Verification failure still takes precedence over continuation.
            if lead.get('email_verified') is False:
                check_lead['email_verified'] = False
        check_config = {**config, 'include_qualified': True} if job.get('first_sent_at') else config
        if not eligible(check_lead, check_config):
            self._finish(job, 'skipped', 'Lead no longer eligible')
            return 'skipped'
        if not is_provider_connected(self._sender._integrations, cid, job['provider']):
            return 'paused'
        if job['provider'] == 'gmail':
            return await self._send_gmail(job, lead)
        # Compare-and-set: only the worker receiving this row may call the provider.
        claimed = (self._db.table('sales_enrollments').update({
            'status': 'processing', 'updated_at': datetime.now(timezone.utc).isoformat(),
        }).eq('id', job['id']).eq('company_id', cid).eq('status', 'pending').execute()).data
        if not claimed:
            return 'skipped'
        try:
            result = await self._sender.push_to_sequence(cid, job['provider'], lead, job['campaign_id'])
            if not result.get('success'):
                self._finish(job, 'needs_review', str(result.get('error') or 'Provider rejected enrollment')[:300])
                return 'needs_review'
            self._finish(job, 'enrolled')
            return 'enrolled'
        except Exception as exc:
            # The provider may have accepted the request before the connection failed.
            # Retrying blindly could restart the sequence for a real person.
            self._finish(job, 'needs_review', f'Check provider before retrying: {exc}'[:300])
            return 'needs_review'

    def run_once(self) -> dict:
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
        self._db.table('sales_enrollments').update({
            'status': 'needs_review', 'last_error': 'Interrupted enrollment; check provider before retrying',
        }).eq('status', 'processing').lt('updated_at', cutoff).execute()
        self._db.rpc('queue_sales_enrollments', {}).execute()
        # Select enabled workspaces first: paused jobs cannot starve other companies.
        totals: dict[str, int] = {}
        for config in self.find_many(enabled=True):
            jobs = (self._db.table('sales_enrollments').select('*')
                    .eq('company_id', config['company_id']).eq('status', 'pending')
                    .lte('next_send_at', datetime.now(timezone.utc).isoformat())
                    .order('created_at').limit(25).execute()).data or []
            for job in jobs:
                try:
                    outcome = asyncio.run(self._enroll(job))
                except Exception as exc:
                    # Pre-send reads can fail transiently. Keep durable work pending.
                    log.warning(f'Sales automation paused for {job["id"]}: {exc}')
                    outcome = 'paused'
                if outcome == 'paused':
                    self._defer(job, 'Sending paused: check mailbox connection, read access and automation settings')
                totals[outcome] = totals.get(outcome, 0) + 1
        return totals

    async def _send_gmail(self, job: dict, lead: dict) -> str:
        from app.repositories.conversation_repository import ConversationRepository, MessageRepository, OUTBOUND
        from app.services.integrations.integration_action_service import IntegrationActionService

        cid, settings = job['company_id'], job['settings']
        account = self._sender._integrations.find_by_address(cid, 'gmail', settings['sender_email'])
        if (not account or account.get('status') != 'connected'
                or (account.get('account_ref') or '') != settings['account_ref']):
            return 'paused'
        if not settings['account_ref']:
            # The integration dispatcher treats an empty account_ref as primary.
            # Refuse if the legacy account is no longer the selected primary.
            primary = self._sender._integrations.get_by_company_and_provider(cid, 'gmail')
            if not primary or primary.get('id') != account.get('id'):
                return 'paused'
        action = IntegrationActionService()
        # Read the actual mailbox before each send. A read failure pauses sending.
        # This also catches opt-outs and delivery failures before message triage runs.
        since = job.get('first_sent_at') or job['created_at']
        stamp = int(datetime.fromisoformat(since.replace('Z', '+00:00')).timestamp())
        query = (f'in:anywhere after:{stamp} '
                 f'(from:"{lead["email"]}" OR '
                 f'((from:mailer-daemon OR from:postmaster) "{lead["email"]}"))')
        check = await action.execute(cid, 'gmail', 'email.find',
                                     {'query': query, 'max_results': 1},
                                     account_ref=settings['account_ref'])
        if not check.get('success') or not isinstance(check.get('data'), dict):
            return 'paused'
        messages = check['data'].get('messages')
        if messages is None and check['data'].get('resultSizeEstimate') == 0:
            messages = []
        if not isinstance(messages, list):
            return 'paused'
        if messages:
            self._finish(job, 'skipped', 'Reply or delivery notice received; Casey should review the conversation')
            self._record_response(job, lead, messages[0])
            return 'skipped'
        index = job['step_index']
        steps = validate_steps(settings['steps'])
        step = steps[index]
        values = {'first_name': (str(lead.get('name') or '').strip() or 'there').split()[0],
                  'name': lead.get('name') or 'there',
                  'company_name': lead.get('company_name') or 'your team'}
        subject, body = (step[k].format_map(values) for k in ('subject', 'body'))
        if any(c in subject for c in '\r\n'):
            self._finish(job, 'needs_review', 'Subject contains a newline')
            return 'needs_review'
        claimed = (self._db.table('sales_enrollments').update({
            'status': 'processing', 'updated_at': datetime.now(timezone.utc).isoformat(),
        }).eq('id', job['id']).eq('company_id', cid).eq('status', 'pending')
            .eq('step_index', index).execute()).data
        if not claimed:
            return 'skipped'
        try:
            result = await action.execute(cid, 'gmail', 'gmail-send-email',
                                          {'to': lead['email'], 'subject': subject,
                                           'body': body, 'bodyType': 'plain'},
                                          account_ref=settings['account_ref'])
            if not result.get('success'):
                self._finish(job, 'needs_review', str(result.get('error') or 'Send failed')[:300])
                return 'needs_review'
            now = datetime.now(timezone.utc)
            # Persist delivery before any secondary bookkeeping that might fail.
            patch = {'step_index': index + 1, 'updated_at': now.isoformat(),
                     'last_error': None,
                     'first_sent_at': job.get('first_sent_at') or now.isoformat(),
                     'status': 'completed' if index + 1 == len(steps) else 'pending'}
            if index + 1 < len(steps):
                patch['next_send_at'] = (now + timedelta(days=steps[index + 1]['delay_days'])).isoformat()
            self._db.table('sales_enrollments').update(patch).eq('id', job['id']).eq('company_id', cid).execute()
            # Delivery is already recorded. A tracking failure must not turn it into
            # a failed send or make a person restart a message that actually went out.
            try:
                conversations = ConversationRepository()
                convo = conversations.for_lead(cid, lead['id'], assigned_agent='outreach_specialist')
                recorded = MessageRepository().record(cid, lead_id=lead['id'], direction=OUTBOUND,
                                           subject=subject, body=body, conversation_id=(convo or {}).get('id'),
                                           provider='gmail', provider_message_id=f'sales:{job["id"]}:{index}')
                if not recorded:
                    raise RuntimeError('message record unavailable')
                if convo:
                    conversations.touch(convo['id'], cid, direction=OUTBOUND)
                self._leads.update(lead['id'], cid, {'last_touch_at': now.isoformat()})
                moved = self._leads.advance_stage(lead['id'], cid, 'contacted', by='outreach_specialist', note=subject[:120],
                    delivery_message_id=recorded.get('id') if isinstance(recorded, dict) else None)
                if isinstance(moved, dict) and not moved.get('ok'):
                    raise RuntimeError(str(moved.get('reason') or 'stage unchanged'))
            except Exception as exc:
                log.warning(f'Sales email sent; tracking incomplete for {job["id"]}: {exc}')
                try:
                    self._db.table('sales_enrollments').update({
                        'last_error': f'Sent; tracking incomplete: {exc}'[:300],
                    }).eq('id', job['id']).eq('company_id', cid).execute()
                except Exception:
                    log.exception('Could not persist sales delivery tracking warning')
            return 'sent'
        except Exception as exc:
            self._finish(job, 'needs_review', f'Check sent mail before retrying: {exc}'[:300])
            return 'needs_review'

    def _record_response(self, job: dict, lead: dict, message: dict):
        """Make the reason a sequence stopped visible on Casey's lead conversation."""
        from email.utils import parseaddr
        from app.repositories.conversation_repository import ConversationRepository, MessageRepository, INBOUND

        sender = parseaddr(str(message.get('sender') or message.get('from') or ''))[1].lower()
        cid = job['company_id']
        if sender == lead['email'].lower():
            body = str(message.get('messageText') or message.get('body') or message.get('preview') or '')
            from app.services.departments.lead_replies import latest_words
            body = latest_words({'raw': {'TextBody': body}})
            subject = str(message.get('subject') or '')
            convo = ConversationRepository().for_lead(cid, lead['id'], assigned_agent='outreach_specialist')
            MessageRepository().record(cid, lead_id=lead['id'], direction=INBOUND,
                                       subject=subject, body=body, conversation_id=(convo or {}).get('id'),
                                       provider='gmail', provider_message_id=message.get('messageId') or message.get('id'))
            if convo:
                ConversationRepository().touch(convo['id'], cid, direction=INBOUND)
            self._leads.advance_stage(lead['id'], cid, 'replied', by='sales_automation', note=subject[:120])
            if (re.search(r'\b(unsubscribe|remove me|do not contact|stop emailing)\b', body, re.I)
                    or re.fullmatch(r'\s*stop[.!]?\s*', body, re.I)):
                self._leads.mark_do_not_contact(lead['id'], cid, reason='Opt-out received by email')
        elif sender.split('@')[0] in ('mailer-daemon', 'postmaster'):
            self._leads.update(lead['id'], cid, {'email_verified': False})


def validate_steps(steps) -> list[dict]:
    if not isinstance(steps, list) or not 1 <= len(steps) <= 5:
        raise ValueError('Provide 1 to 5 email steps with subject, body and delay_days')
    allowed = {'first_name', 'name', 'company_name'}
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ValueError('Each email step must be an object')
        delay = step.get('delay_days')
        if type(delay) is not int or (delay != 0 if index == 0 else not 1 <= delay <= 30):
            raise ValueError('First delay_days must be 0; later delays must be 1 to 30 days')
        for key in ('subject', 'body'):
            text = step.get(key)
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f'Each step needs a {key}')
            for _, field, spec, conversion in Formatter().parse(text):
                if field is not None and (field not in allowed or spec or conversion):
                    raise ValueError('Use only {first_name}, {name} and {company_name} placeholders')
        if '\n' in step['subject'] or '\r' in step['subject']:
            raise ValueError('Subject must be one line')
    return steps
