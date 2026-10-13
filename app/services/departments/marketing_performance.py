"""Actual comparable reports for weekly prioritisation, not simulated growth."""
import math


def compare(provider: str, recent: dict, previous: dict) -> list[dict]:
    if (not recent.get('data') or not previous.get('data') or recent.get('failure') or previous.get('failure')
            or not recent.get('resolved') or not previous.get('resolved')):
        return []
    identity = 'property_id' if provider == 'google_analytics' else 'site'
    if not recent.get(identity) or recent.get(identity) != previous.get(identity):
        return []
    def totals(report):
        data = report['data']
        return data.get('totals') or ((data.get('rows') or [{}])[0] if len(data.get('rows') or []) == 1 else {})
    now, before = totals(recent), totals(previous)
    metrics = ('sessions', 'activeUsers', 'screenPageViews') if provider == 'google_analytics' else ('clicks', 'impressions')
    out = []
    for metric in metrics:
        try:
            a, b = float(now[metric]), float(before[metric])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(a) or not math.isfinite(b) or min(a, b) < 0:
            continue
        out.append({'id': f'{provider}:{metric}', 'metric': metric, 'recent': a, 'previous': b,
                    'change': a - b, 'change_percent': round(100 * (a - b) / b, 2) if b else None,
                    'source': recent[identity]})
    return out


def collect(company_id: str, website: str) -> dict:
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService
    from app.core.async_bridge import run_async
    from app.services.departments.marketing_setup_progress import connections
    reports = AnalyticsReportsService()
    out = {'observations': [], 'limitations': [], 'windows': {
        'google_analytics': 'Two adjacent 7-day periods ending yesterday (property timezone)',
        'google_search_console': 'Two adjacent 7-day periods, excluding today and the latest 3 days (UTC)'}}
    if not website:
        out['limitations'].append('No company website recorded; site-matched reports unavailable.')
        return out
    for connection in connections(company_id):
        provider = connection['provider']
        if connection['connected'] is not True:
            out['limitations'].append(f'{provider}: not connected or connection status unavailable')
            continue
        try:
            if provider == 'google_analytics':
                recent = run_async(reports.ga4_report(company_id, days=7, dimensions=[], complete_days=True, site_hint=website))
                previous = run_async(reports.ga4_report(company_id, days=7, dimensions=[], offset_days=7, complete_days=True, site_hint=website))
            else:
                recent = run_async(reports.search_console_report(company_id, days=7, dimensions=[], row_limit=1, offset_days=3, complete_days=True, site_hint=website))
                previous = run_async(reports.search_console_report(company_id, days=7, dimensions=[], row_limit=1, offset_days=10, complete_days=True, site_hint=website))
            found = compare(provider, recent, previous)
            out['observations'].extend(found)
            if not found:
                out['limitations'].append(f'{provider}: no comparable site-matched reports; priorities unchanged from this source')
        except Exception:
            out['limitations'].append(f'{provider}: reports could not be read; no performance conclusion')
    return out


def changes(raw: dict, evidence: dict, planned: dict | None) -> list[dict]:
    tasks = {t['id']: t for t in ((planned or {}).get('this_week') or []) + ((planned or {}).get('earlier') or [])}
    valid = {o['id'] for o in evidence.get('observations') or []}
    out, seen = [], set()
    for item in raw.get('performance_changes') or []:
        if not isinstance(item, dict):
            continue
        task_id, refs, priority = item.get('plan_task'), item.get('evidence_ids'), item.get('priority')
        if (task_id not in tasks or task_id in seen or not isinstance(refs, list) or not refs
                or not set(str(r) for r in refs).issubset(valid) or type(priority) is not int or not 1 <= priority <= 99):
            continue
        seen.add(task_id)
        out.append({'plan_task': task_id, 'task': tasks[task_id]['task'], 'priority': priority,
                    'evidence_ids': refs, 'rationale': str(item.get('rationale') or '')[:500]})
    return out


def lines(review: dict) -> list[str]:
    evidence = review.get('evidence') or {}
    out = []
    if evidence.get('observations'):
        out += ['', '*Results used for this week’s priorities*']
        for provider, window in evidence.get('windows', {}).items():
            if any(o['id'].startswith(provider + ':') for o in evidence['observations']):
                out.append(f'- {provider}: {window}')
        for o in evidence['observations']:
            percent = f" ({o['change_percent']:+g}%)" if o['change_percent'] is not None else ' (no percentage: previous value was zero)'
            out.append(f"- {o['id']}: {o['previous']:g} → {o['recent']:g}{percent}; source: {o['source']}")
    if review.get('changes'):
        out += ['', '*Priority changes — director’s recommendation*']
        out += [f"- Priority {c['priority']}: {c['task']} — {c['rationale']} (evidence: {', '.join(c['evidence_ids'])})" for c in review['changes']]
    if evidence.get('limitations'):
        out += ['', '*Performance data unavailable*'] + ['- ' + l for l in evidence['limitations']]
    return out
