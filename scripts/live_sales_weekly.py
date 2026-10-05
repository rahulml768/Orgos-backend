"""Run an actually due Sales weekly review with a small real prospecting budget."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--company-id', required=True)
    parser.add_argument('--max-new-prospects', type=int, default=3)
    parser.add_argument('--retry-now', action='store_true', help='Explicit manual retry of failed weekly work after a repair')
    args = parser.parse_args()
    if not 1 <= args.max_new_prospects <= 5:
        raise ValueError('Live smoke-test prospect limit must be between 1 and 5')
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.repositories.department_signal_repository import DepartmentSignalRepository
    from app.services.departments.loop import DepartmentLoop
    from app.services.departments.weekly import WeeklyReview, WEEKLY_REVIEW
    from app.services.departments.charters import SALES, charter_for
    from app.services.company.guardrail_service import GuardrailService
    company = CompanyRepository().get_by_id(args.company_id)
    dept = next(d for d in DepartmentRepository().get_by_company(args.company_id)
                if d.get('status') == 'active' and charter_for(d['name']) is SALES)
    store = DepartmentSignalRepository()
    weekly = WeeklyReview(DepartmentLoop())
    now = datetime.now(timezone.utc)
    due, why, answer = weekly.due(store, company, dept, now)
    if args.retry_now and not due:
        latest = store.latest(args.company_id, dept['name'], WEEKLY_REVIEW, exclude_escalations=True) or {}
        if latest.get('outcome') != 'failed' or int((latest.get('payload') or {}).get('attempt', 1)) >= 3:
            raise ValueError('Manual retry requires failed work with an attempt remaining')
        due, why = True, 'owner-requested live retry after repair'
    guardrails = GuardrailService().get_guardrails(args.company_id)
    guardrails = {**guardrails, 'department_autonomy': {
        **(guardrails.get('department_autonomy') or {}),
        'max_new_prospects_per_week': args.max_new_prospects,
        'max_leads_per_recovery': args.max_new_prospects}}
    report = {'company_id': args.company_id, 'due': due, 'why': why,
              'scope': 'Real weekly decision, live research, stored leads and approval drafts; customer sends require approval.'}
    if due:
        report['result'] = weekly.run(company, dept, SALES, guardrails, now, why, answer)
    latest = store.latest(args.company_id, dept['name'], WEEKLY_REVIEW, exclude_escalations=True) or {}
    report['signal'] = {k: latest.get(k) for k in ('id', 'outcome', 'outcome_note', 'created_at')}
    report['prospecting'] = (latest.get('payload') or {}).get('prospecting')
    report['passed'] = latest.get('outcome') in ('done', 'prepared', 'queued')
    path = ROOT / 'storage' / 'sales-live-tests' / 'production-weekly.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, default=str))
    return not report['passed']


if __name__ == '__main__':
    raise SystemExit(main())
