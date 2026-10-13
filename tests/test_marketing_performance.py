from app.services.departments.marketing_performance import compare, changes, lines


def report(value, identity='properties/1'):
    return {'resolved': True, 'property_id': identity, 'data': {'rows': [{'sessions': str(value)}]}}


def test_comparable_reports_and_zero_baseline():
    obs = compare('google_analytics', report(15), report(10))
    assert obs[0]['change_percent'] == 50 and obs[0]['change'] == 5
    assert compare('google_analytics', report(2), report(0))[0]['change_percent'] is None


def test_failed_mismatched_and_nonfinite_reports_never_create_trends():
    assert compare('google_analytics', report(15), report(10, 'properties/2')) == []
    assert compare('google_analytics', {**report(15), 'failure': 'error'}, report(10)) == []
    assert compare('google_analytics', report('NaN'), report(10)) == []
    assert compare('google_analytics', {}, {}) == []


def test_priority_changes_require_real_tasks_and_measured_evidence():
    plan = {'this_week': [{'id': 'blog', 'task': 'Refresh blog'}], 'earlier': []}
    evidence = {'observations': compare('google_analytics', report(15), report(10))}
    raw = {'performance_changes': [
        {'plan_task': 'fake', 'priority': 1, 'evidence_ids': ['google_analytics:sessions']},
        {'plan_task': 'blog', 'priority': 1, 'evidence_ids': ['invented']},
        {'plan_task': 'blog', 'priority': 2, 'evidence_ids': ['google_analytics:sessions'], 'rationale': 'Review landing copy'},
    ]}
    assert changes(raw, evidence, plan) == [{'plan_task': 'blog', 'task': 'Refresh blog', 'priority': 2,
        'evidence_ids': ['google_analytics:sessions'], 'rationale': 'Review landing copy'}]
    assert changes(raw, {}, plan) == []


def test_missing_reports_keep_planning_available_without_fabricating_metrics(monkeypatch):
    from app.services.departments import marketing_performance as performance
    from app.services.departments import marketing_setup_progress
    monkeypatch.setattr(marketing_setup_progress, 'connections', lambda _: [{'provider': 'google_analytics', 'connected': False}])
    evidence = performance.collect('a', 'https://example.com')
    assert evidence['observations'] == [] and evidence['limitations']
    assert 'not connected' in '\n'.join(lines({'evidence': evidence}))


def test_search_console_aggregate_window_comparison():
    recent = {'resolved': True, 'site': 'sc-domain:example.com', 'data': {'totals': {'clicks': 5, 'impressions': 40}}}
    earlier = {'resolved': True, 'site': 'sc-domain:example.com', 'data': {'totals': {'clicks': 10, 'impressions': 40}}}
    out = compare('google_search_console', recent, earlier)
    assert out[0]['change_percent'] == -50 and out[1]['change'] == 0


def test_collection_requests_adjacent_complete_windows_and_matching_site(monkeypatch):
    from app.services.departments import marketing_performance as performance, marketing_setup_progress
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService
    calls = []
    monkeypatch.setattr(marketing_setup_progress, 'connections', lambda _: [
        {'provider': 'google_analytics', 'connected': True}, {'provider': 'google_search_console', 'connected': True}])
    async def ga(*args, **kw):
        calls.append(('ga', kw))
        return report(10 if kw.get('offset_days') else 15)
    async def gsc(*args, **kw):
        calls.append(('gsc', kw))
        return {'resolved': True, 'site': 'sc-domain:example.com', 'data': {'totals': {'clicks': 4, 'impressions': 20}}}
    monkeypatch.setattr(AnalyticsReportsService, 'ga4_report', ga)
    monkeypatch.setattr(AnalyticsReportsService, 'search_console_report', gsc)
    evidence = performance.collect('a', 'https://example.com')
    assert evidence['observations']
    assert [c[1].get('offset_days', 0) for c in calls] == [0, 7, 3, 10]
    assert all(c[1]['days'] == 7 and c[1]['complete_days'] and c[1]['site_hint'] == 'https://example.com' for c in calls)


def test_ga4_matches_web_stream_and_uses_closed_period(monkeypatch):
    from app.services.analytics import analytics_reports_service as module
    from app.core.async_bridge import run_async
    service = module.AnalyticsReportsService()
    monkeypatch.setattr(module, 'is_provider_connected', lambda *a: True)
    monkeypatch.setattr(service, '_account', lambda *a: ('account', False))
    async def token(*a): return 'fake-token'
    monkeypatch.setattr(service, '_token', token)
    sent = []
    async def proxy(client, token, account, eu, method, url, payload=None):
        if url.endswith('accountSummaries'):
            return 200, {'accountSummaries': [{'propertySummaries': [{'property': 'properties/1'}, {'property': 'properties/2'}]}]}
        if url.endswith('/dataStreams'):
            domain = 'other.example' if '/1/' in url else 'example.com'
            return 200, {'dataStreams': [{'webStreamData': {'defaultUri': 'https://' + domain}}]}
        sent.append((url, payload))
        return 200, {'metricHeaders': [{'name': 'sessions'}], 'rows': [{'metricValues': [{'value': '12'}]}]}
    monkeypatch.setattr(service, '_proxy', proxy)
    result = run_async(service.ga4_report('a', days=7, dimensions=[], complete_days=True, offset_days=7, site_hint='https://example.com'))
    assert result['property_id'] == 'properties/2'
    assert sent[0][1]['dateRanges'] == [{'startDate': '14daysAgo', 'endDate': '8daysAgo'}]
