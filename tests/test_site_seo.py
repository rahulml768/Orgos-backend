"""The search plan's data is read from the site, Search Console and searches - never estimated."""

import asyncio

import app.services.departments.marketing_setup as setup
from app.services.departments import site_seo


def _page(url, **kw):
    return {'url': url, 'status': 200, 'title': f'Title of {url}', 'title_length': 20,
            'meta_description': 'A description.', 'meta_description_length': 14, 'h1_text': 'Heading',
            'h1_count': 1, 'robots_meta': '', 'canonical': '', **kw}


def test_indexing_says_only_what_the_page_itself_shows():
    assert site_seo.indexing({'url': 'https://our.example/a', 'status': 404}) == 'not indexable: HTTP 404'
    assert 'noindex' in site_seo.indexing(_page('https://our.example/a', robots_meta='noindex, follow'))
    assert site_seo.indexing(_page('https://our.example/a', canonical='https://our.example/b')) \
        == 'canonical points to https://our.example/b'
    # A canonical to itself, relative or with a trailing slash, is not a fault.
    assert site_seo.indexing(_page('https://our.example/a', canonical='/a/')) == 'indexable as far as the page shows'


def test_a_site_without_a_sitemap_is_read_through_its_own_links(monkeypatch):
    from app.services.seo.seo_audit_service import SeoAuditService
    from app.services.seo.website_crawler import WebsiteCrawler
    home = 'https://our.example'
    monkeypatch.setattr(SeoAuditService, 'gather', lambda self, url, max_pages=20: {
        'robots': {'exists': True, 'sitemaps': []}, 'sitemap': {'reachable': False}, 'pages': [_page(home)]})
    monkeypatch.setattr(SeoAuditService, '_page', lambda self, url: _page(url))
    monkeypatch.setattr(WebsiteCrawler, '_fetch', lambda self, url: '<html></html>')
    monkeypatch.setattr(WebsiteCrawler, '_prioritized_links', lambda self, html, base: [
        home + '/', home + '/pricing', home + '/login', home + '/brochure.pdf', home + '/features'])
    out = site_seo.crawl(home)
    assert [p['url'] for p in out['pages']] == [home, home + '/pricing', home + '/features']
    assert out['sitemap']['found'] is False and out['robots_txt']['found'] is True
    assert out['duplicate_titles'] == []


def test_searches_carry_only_what_was_measured(monkeypatch):
    monkeypatch.setattr(site_seo, 'crawl', lambda website: {'read': True, 'pages': [
        _page('https://our.example'), _page('https://our.example/pricing')]})
    monkeypatch.setattr(site_seo, 'search_console', lambda cid, website, urls: {
        'connected': True, 'top_queries': [{'query': 'client portal software', 'clicks': 4, 'impressions': 300,
                                            'position': 11.2}],
        'index_status': [{'url': 'https://our.example/pricing', 'verdict': 'PASS',
                          'coverage': 'Submitted and indexed', 'last_crawled': '2026-11-01'}]})
    monkeypatch.setattr(setup, 'ask_json', lambda *a, **k: {'searches': [
        {'phrase': 'client portal software', 'intent': 'category'},
        {'phrase': 'all‑in‑one agency tool', 'intent': 'category'},
        {'phrase': 'Our Co pricing', 'intent': 'purchase'}]})
    monkeypatch.setattr('app.services.seo_data_service.is_configured', lambda: False)
    monkeypatch.setattr('app.core.tavily_client.web_search', lambda q, **k: [
        {'url': 'https://our.example/pricing' if q == 'Our Co' else 'https://lists.example/best-tools',
         'title': 'A page'}])
    out = site_seo.gather({'name': 'Our Co', 'website': 'https://our.example'}, 'c1', 'india', ['Rival'])
    by = {s['phrase']: s for s in out['searches']}
    # The company's name is searched once, by code; a model phrase carrying it is dropped.
    assert list(by) == ['client portal software', 'all-in-one agency tool', 'Our Co']
    assert all(s['monthly_searches'] is None for s in out['searches'])
    assert 'not measured' in out['how_it_was_read'] and "not Google's ranking" in out['how_it_was_read']
    assert by['client portal software']['search_console'] == {'clicks': 4, 'impressions': 300, 'position': 11.2}
    assert by['Our Co']['our_site_in_web_results'] and not by['client portal software']['our_site_in_web_results']
    assert by['client portal software']['web_results'] == [{'page': 'lists.example/best-tools', 'title': 'A page'}]
    pricing = next(p for p in out['crawl']['pages'] if p['url'].endswith('/pricing'))
    assert pricing['google_index']['coverage'] == 'Submitted and indexed'


def test_a_keyword_tool_gives_the_volume_and_names_where(monkeypatch):
    monkeypatch.setattr('app.services.seo_data_service.is_configured', lambda: True)
    seen = {}
    monkeypatch.setattr('app.services.seo_data_service.keyword_data', lambda kws, location='': seen.update(
        location=location) or {'success': True, 'keywords': [{'keyword': 'client portal software', 'volume': 880}]})
    monkeypatch.setattr('app.core.tavily_client.web_search', lambda q, **k: [])
    out, tool = site_seo._measured([{'phrase': 'client portal software', 'intent': 'category'}], 'india',
                                   'our.example', {})
    assert out[0]['monthly_searches'] == 880 and seen['location'] == 'India' and 'India' in tool


def test_a_company_without_a_website_gets_no_search_data():
    assert site_seo.gather({'name': 'Our Co'}, 'c1') == {}


def test_search_console_reports_searches_pages_and_googles_index_verdict(monkeypatch):
    from app.services.analytics import analytics_reports_service as reports
    svc = reports.AnalyticsReportsService.__new__(reports.AnalyticsReportsService)
    svc._integrations = None
    monkeypatch.setattr(reports, 'is_provider_connected', lambda *a: True)
    monkeypatch.setattr(svc, '_account', lambda cid, provider: ('acct', 'user'))

    async def token(client, account_id):
        return 'tok'

    async def proxy(client, token, account_id, eu, method, url, body=None):
        if url.endswith('/sites'):
            return 200, {'siteEntry': [{'siteUrl': 'sc-domain:our.example', 'permissionLevel': 'siteOwner'}]}
        if 'urlInspection' in url:
            return 200, {'inspectionResult': {'indexStatusResult': {
                'verdict': 'NEUTRAL', 'coverageState': 'Crawled - currently not indexed',
                'lastCrawlTime': '2026-11-02T10:00:00Z'}}}
        dim = body['dimensions'][0]
        return 200, {'rows': [{'keys': ['client portal' if dim == 'query' else 'https://our.example/'],
                               'clicks': 3, 'impressions': 120, 'ctr': 0.025, 'position': 8.4}]}
    monkeypatch.setattr(svc, '_token', token)
    monkeypatch.setattr(svc, '_proxy', proxy)
    out = asyncio.run(svc.search_console_seo('c1', site_hint='https://our.example',
                                             urls=['https://our.example/pricing']))
    assert out['site'] == 'sc-domain:our.example'
    assert out['top_queries'][0]['query'] == 'client portal' and out['top_pages'][0]['page'] == 'https://our.example/'
    assert out['index_status'] == [{'url': 'https://our.example/pricing', 'verdict': 'NEUTRAL',
                                    'coverage': 'Crawled - currently not indexed', 'last_crawled': '2026-11-02',
                                    'google_canonical': None}]
    monkeypatch.setattr(reports, 'is_provider_connected', lambda *a: False)
    assert asyncio.run(svc.search_console_seo('c1', site_hint='https://our.example')) == {'connected': False}


def test_the_strategy_reads_the_four_week_plan_and_site_data_ahead_of_rival_pages(monkeypatch):
    from app.services.departments import strategy_document
    asked = []
    rivals = [{'name': f'Rival {i}', 'url': f'https://rival{i}.example', 'page_excerpt': 'x' * 3000}
              for i in range(20)]
    monkeypatch.setattr(strategy_document, 'evidence', lambda cid: {
        'company': {'name': 'Our Co'}, 'discovered_competitors': rivals, 'foundation': {},
        'four_week_plan': {'weeks': [{'week': 1, 'theme': 'PLAN-WEEK-ONE'}]}})
    full = '\n'.join(f'## {i}. Part' for i in range(1, 8))
    monkeypatch.setattr(setup, 'write_markdown', lambda p, k='', t=16000: asked.append(p) or full)
    monkeypatch.setattr(setup, 'remove_unsupported', lambda c, e, note='': c)
    out = strategy_document.write('c1', 'a strategy', extra={'site_seo': {'searches': ['SEO-DATA']}})
    assert out == full
    # Twenty rivals' pages once pushed the plan out of what the writer reads.
    assert 'PLAN-WEEK-ONE' in asked[0] and asked[0].index('SEO-DATA') < asked[0].index('Rival 0')
    assert 'search plan' in asked[0]
