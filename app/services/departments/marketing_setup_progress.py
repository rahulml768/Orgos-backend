"""One durable progress card in Alex's plan thread; no external messages."""
from uuid import uuid5, NAMESPACE_URL
from app.core.logger import get_logger

log = get_logger(__name__)
PROVIDERS = ('google_search_console', 'google_analytics')


def connections(company_id: str) -> list[dict]:
    from app.repositories.integration_repository import IntegrationRepository
    from app.utils.provider_utils import is_provider_connected
    repo = IntegrationRepository()

    def one(provider: str) -> dict:
        try:
            connected = is_provider_connected(repo, company_id, provider)
        except Exception:
            connected = None  # Unknown is not disconnected.
        return {'provider': provider, 'connected': connected}

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(PROVIDERS) or 1) as pool:
        return list(pool.map(one, PROVIDERS))


def publish(company_id: str, pending: bool = True) -> None:
    from app.services.company.growth_plan_service import open_plan_thread
    from app.repositories.chat_repository import ChatMessageRepository, ChatSessionRepository
    try:
        session_id = open_plan_thread(company_id)
        if not session_id:
            return
        message_id = str(uuid5(NAMESPACE_URL, f'marketing-setup:{company_id}'))
        repo = ChatMessageRepository()
        row = {'id': message_id, 'session_id': session_id, 'role': 'assistant',
               'content': "I'm preparing your Marketing foundation. You can follow the research, plan and saved documents below. Search Console and Analytics are optional; I'll continue from website evidence if you skip them.",
               'metadata': {'proactive': True, 'marketing_setup_card': True, 'marketing_setup_pending': pending}}
        repo._db.table('chat_messages').upsert(row, on_conflict='id', ignore_duplicates=True).execute()
        repo._db.table('chat_messages').update({'metadata': row['metadata']}).eq('id', message_id).eq('session_id', session_id).execute()
        ChatSessionRepository().touch(session_id)
    except Exception as exc:
        log.warning('Marketing progress card unavailable: %s', type(exc).__name__)


def analytics_evidence(company_id: str, website: str = '') -> dict:
    """Read connected reports once at planning time; absence never blocks drafting."""
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService
    from app.core.async_bridge import run_async
    reports = AnalyticsReportsService()
    out = {}
    for item in connections(company_id):
        provider = item['provider']
        if item['connected'] is not True:
            out[provider] = {'available': False, 'reason': 'Not connected' if item['connected'] is False else 'Connection status unavailable'}
            continue
        try:
            coro = reports.ga4_report(company_id, days=28) if provider == 'google_analytics' else reports.search_console_report(company_id, days=28, site_hint=website or None)
            out[provider] = run_async(coro)
        except Exception:
            out[provider] = {'available': False, 'reason': 'Connected account report could not be read'}
    return out
