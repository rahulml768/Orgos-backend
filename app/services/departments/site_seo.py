"""What search engines see of the company's own site, read by code for the playbook's search plan.

The search plan used to be written from the company's description alone. It proposed pages, titles
and search phrases for a site nobody had looked at, so it could not say which page had no
description, which one was kept out of the index, or whether anyone searched for what it proposed.
This reads the pages themselves, asks Search Console when it is connected, and measures each
proposed search phrase where a source can. What nothing measured is marked as not measured, never
estimated.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

from app.core.logger import get_logger

log = get_logger(__name__)

#: Pages read per site: the pages a buyer lands on, few enough to stay one short table.
PAGES = 12
#: Search phrases proposed, then measured.
SEARCHES = 8
#: Links that are files or account screens, not pages anyone searches for.
_NOT_A_PAGE = re.compile(r'\.(pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|pptx?|mp4)$'
                         r'|/(log-?in|sign-?in|sign-?up|register|cart|checkout|account|my-account)(/|$)', re.I)
#: Dashes a model writes that look like a hyphen and are not one, so a search would not match.
_DASHES = str.maketrans({c: '-' for c in '‐‑‒–—−'})


def _host(url: str) -> str:
    return (urlsplit(url if '://' in url else 'https://' + url).hostname or '').lower().removeprefix('www.')


def _key(url: str) -> str:
    return str(url or '').split('#')[0].rstrip('/').lower()


def indexing(page: dict) -> str:
    """What the page itself tells a search engine about indexing it."""
    status = page.get('status')
    if status != 200:
        return f'not indexable: HTTP {status or "no answer"}'
    if 'noindex' in str(page.get('robots_meta') or '').lower():
        return 'kept out of search by a noindex tag'
    canonical = str(page.get('canonical') or '').strip()
    if canonical and _key(urljoin(str(page.get('url') or ''), canonical)) != _key(page.get('url')):
        return f'canonical points to {urljoin(str(page.get("url") or ""), canonical)}'
    return 'indexable as far as the page shows'


def _row(page: dict) -> dict:
    row = {'url': page.get('url'), 'status': page.get('status')}
    if page.get('status') == 200:
        row.update({'title': page.get('title') or '', 'title_chars': page.get('title_length') or 0,
                    'meta_description': (page.get('meta_description') or '')[:170],
                    'meta_description_chars': page.get('meta_description_length') or 0,
                    'h1': page.get('h1_text') or '', 'h1_count': page.get('h1_count') or 0})
    row['indexing'] = indexing(page)
    return row


def crawl(website: str) -> dict:
    """The robots file, the sitemap and up to PAGES pages, each with what a search engine reads."""
    from app.services.seo.seo_audit_service import SeoAuditService
    from app.services.seo.website_crawler import WebsiteCrawler
    audit = SeoAuditService()
    facts = audit.gather(website, max_pages=PAGES)
    if facts.get('error'):
        return {'read': False, 'reason': facts.get('detail') or facts['error']}
    pages = list(facts.get('pages') or [])
    home = next((p for p in pages if p.get('status') == 200), None)
    if home and len(pages) < PAGES:
        # Without a sitemap the audit reads the home page alone; the site's own links find the rest.
        crawler = WebsiteCrawler()
        seen = {_key(p.get('url')) for p in pages}
        links = [u for u in crawler._prioritized_links(crawler._fetch(home['url']) or '', home['url'])
                 if _key(u) not in seen and not _NOT_A_PAGE.search(urlsplit(u).path)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            for page in pool.map(audit._page, links[:PAGES - len(pages)]):
                if _key(page.get('url')) not in seen:
                    seen.add(_key(page.get('url')))
                    pages.append(page)
    ok = [p for p in pages if p.get('status') == 200]
    robots, sitemap = facts.get('robots') or {}, facts.get('sitemap') or {}
    return {'read': True,
            'robots_txt': {'found': bool(robots.get('exists')), 'sitemaps_listed': robots.get('sitemaps') or [],
                           'disallow_rules': robots.get('disallow_count') or 0,
                           'blocks_css_or_js': bool(robots.get('blocks_assets'))},
            'sitemap': {'found': bool(sitemap.get('reachable')), 'url': sitemap.get('url'),
                        'urls_listed': sitemap.get('url_count')},
            'pages': [_row(p) for p in pages[:PAGES]],
            'duplicate_titles': audit._dupes(p.get('title') for p in ok),
            'duplicate_descriptions': audit._dupes(p.get('meta_description') for p in ok)}


def search_console(company_id: str, website: str, urls: list[str]) -> dict:
    """Search Console's searches, pages and index verdicts, or {'connected': False}."""
    from app.core.async_bridge import run_async
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService
    try:
        return run_async(AnalyticsReportsService().search_console_seo(company_id, site_hint=website, urls=urls))
    except Exception as exc:
        log.warning('Search Console not read for the search plan: %s', type(exc).__name__)
        return {'connected': None, 'error': 'Search Console could not be read'}


def _phrases(company: dict, pages: list[dict], console: dict, rivals: list[str]) -> list[dict]:
    """The searches a buyer would type for what this company sells: a proposal, measured below."""
    from app.services.departments.marketing_setup import ask_json
    answer = ask_json(
        f'Propose the {SEARCHES} searches a buyer types into a search engine when looking for what this company '
        'sells, from its own pages below. Two to six words each, in the language its pages use, all different: '
        'the category in a buyer\'s plain words, the problem it solves, the thing sold with who it is for, and '
        'comparisons. A comparison may name a company only from RIVALS; never name this company, and never use '
        'a product name only this company uses. Return JSON {"searches": [{"phrase": "", "intent": '
        '"category|problem|comparison|purchase"}]}.\n'
        + json.dumps({'name': company.get('name'), 'description': (company.get('description') or '')[:1200],
                      'pages': [{'title': p.get('title'), 'h1': p.get('h1')} for p in pages if p.get('title')],
                      'searches_that_already_find_it': [r.get('query') for r in console.get('top_queries') or []][:10],
                      'RIVALS': rivals[:8]}, ensure_ascii=False), 1500)
    name = str(company.get('name') or '').strip()
    # The company's own name is searched once, by code, below; asked not to, the model still wrote it in.
    out, seen = [], {name.casefold()} if name else set()
    for item in answer.get('searches') or []:
        phrase = ' '.join(str((item or {}).get('phrase') or '').translate(_DASHES).split()).strip(' "\'') \
            if isinstance(item, dict) else ''
        if 3 <= len(phrase) <= 80 and phrase.casefold() not in seen and not (name and name.casefold() in phrase.casefold()):
            seen.add(phrase.casefold())
            out.append({'phrase': phrase, 'intent': str(item.get('intent') or '')[:20]})
    # Whether a search for the name itself finds the site: a name shared with other products is lost there.
    return out[:SEARCHES] + ([{'phrase': name, 'intent': 'our name'}] if name else [])


def _measured(searches: list[dict], market: str, own_host: str, console: dict) -> tuple[list[dict], str]:
    """Each phrase with what was measured for it: monthly searches from a keyword tool, Search Console's
    numbers, and the pages a web search returns for it now."""
    from app.core.tavily_client import web_search
    from app.services import seo_data_service as keyword_tool
    volumes, tool = {}, ''
    if keyword_tool.is_configured():
        where = market.title() if market else 'United States'
        got = keyword_tool.keyword_data([s['phrase'] for s in searches], location=where)
        if got.get('success'):
            volumes = {str(r.get('keyword') or '').casefold(): r.get('volume') for r in got.get('keywords') or []}
            tool = f'DataForSEO, monthly searches in {where}'
    found_by = {str(r.get('query') or '').casefold(): r for r in console.get('top_queries') or []}

    def results(phrase: str) -> list[dict]:
        try:
            return [h for h in web_search(phrase, max_results=5, depth='basic', country=market or None)
                    if h.get('url')][:5]
        except Exception as exc:
            log.debug('Search for %r not read: %s', phrase, type(exc).__name__)
            return []

    with ThreadPoolExecutor(max_workers=4) as pool:
        hits = list(pool.map(results, [s['phrase'] for s in searches]))
    out = []
    for s, found in zip(searches, hits):
        mine = found_by.get(s['phrase'].casefold())
        out.append({**s,
                    'monthly_searches': volumes.get(s['phrase'].casefold()),
                    'search_console': {k: mine.get(k) for k in ('clicks', 'impressions', 'position')} if mine else None,
                    'web_results': [{'page': _host(h['url']) + (urlsplit(h['url']).path.rstrip('/') or ''),
                                     'title': str(h.get('title') or '')[:80]} for h in found],
                    'our_site_in_web_results': any(_host(h['url']).endswith(own_host) for h in found) if own_host else False})
    return out, tool


def gather(company: dict, company_id: str, market: str = '', rivals: list[str] | None = None) -> dict:
    """Everything the search plan may state, read now; {} for a company with no website."""
    website = str(company.get('website') or '').strip()
    if not website:
        return {}
    site = crawl(website)
    urls = [p['url'] for p in site.get('pages') or [] if p.get('status') == 200]
    console = search_console(company_id, website, urls) if urls else {'connected': None}
    # Google's own verdict beside the page it is about, where Search Console gave one.
    verdicts = {_key(v.get('url')): v for v in console.get('index_status') or []}
    for row in site.get('pages') or []:
        if _key(row.get('url')) in verdicts:
            v = verdicts[_key(row['url'])]
            row['google_index'] = {k: v.get(k) for k in ('verdict', 'coverage', 'last_crawled')}
    try:
        searches, tool = _measured(_phrases(company, site.get('pages') or [], console, list(rivals or [])),
                                   market, _host(website), console)
    except Exception as exc:
        log.warning('Search phrases not measured: %s', type(exc).__name__)
        searches, tool = [], ''
    return {'how_it_was_read': (
                'Read by code from the live site'
                + (' and Search Console' if console.get('connected') and not console.get('error') else '')
                + '. web_results are the pages a web search returns now, not Google\'s ranking. '
                + ('monthly_searches comes from ' + tool + '.' if tool else
                   'No keyword tool is connected, so monthly_searches was not measured for any phrase.')),
            'crawl': site,
            'search_console': console if console.get('connected') else {'connected': False},
            'searches': searches}
