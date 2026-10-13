from types import SimpleNamespace
from app.services.departments import marketing_setup_progress as progress


def test_progress_is_one_message_and_terminal_update_stops_pending(monkeypatch):
    from app.services.company import growth_plan_service as growth
    from app.repositories.chat_repository import ChatMessageRepository, ChatSessionRepository
    stored, filters = {}, {}
    class Query:
        def upsert(self, row, **kw):
            assert kw['ignore_duplicates'] is True
            stored.setdefault(row['id'], dict(row))
            return self
        def update(self, patch): self.patch = patch; return self
        def eq(self, key, value): filters[key] = value; return self
        def execute(self):
            if hasattr(self, 'patch'):
                assert filters['session_id'] == 'plan-thread'
                stored[filters['id']].update(self.patch)
            return SimpleNamespace(data=[])
    monkeypatch.setattr(growth, 'open_plan_thread', lambda _: 'plan-thread')
    monkeypatch.setattr(ChatMessageRepository, '__init__', lambda self: setattr(self, '_db', SimpleNamespace(table=lambda _: Query())))
    monkeypatch.setattr(ChatSessionRepository, 'touch', lambda *a: None)
    progress.publish('company-a')
    progress.publish('company-a', False)
    assert len(stored) == 1
    meta = next(iter(stored.values()))['metadata']
    assert meta['marketing_setup_card'] is True and meta['marketing_setup_pending'] is False


def test_connection_failure_is_unknown_not_disconnected(monkeypatch):
    from app.utils import provider_utils
    def unavailable(*a): raise RuntimeError('unavailable')
    monkeypatch.setattr(provider_utils, 'is_provider_connected', unavailable)
    assert all(item['connected'] is None for item in progress.connections('a'))


def test_optional_connections_do_not_block_or_call_reports(monkeypatch):
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService
    monkeypatch.setattr(progress, 'connections', lambda _: [{'provider': 'google_analytics', 'connected': False},
        {'provider': 'google_search_console', 'connected': None}])
    monkeypatch.setattr(AnalyticsReportsService, 'ga4_report', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('no access')))
    result = progress.analytics_evidence('a')
    assert result['google_analytics']['reason'] == 'Not connected'
    assert result['google_search_console']['available'] is False


def test_connected_reports_are_passed_as_actual_evidence(monkeypatch):
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService
    monkeypatch.setattr(progress, 'connections', lambda _: [{'provider': 'google_analytics', 'connected': True}])
    async def report(*a, **kw): return {'rows': [{'sessions': 42}]}
    monkeypatch.setattr(AnalyticsReportsService, 'ga4_report', report)
    assert progress.analytics_evidence('a')['google_analytics']['rows'][0]['sessions'] == 42
