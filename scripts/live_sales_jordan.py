"""Live sales Jordan probe: workspace health reads + public-only model inputs.

Lead persistence and artifact/memory writes are isolated locally. No email sends,
campaign activation, production lead edits or paid contact enrichment occur.
No workspace profile, agent prompt, memory or private leads are sent to a model.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from types import SimpleNamespace
from html.parser import HTMLParser


class PublicText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(data.strip())

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class ProbeLeads:
    def __init__(self):
        self.rows = []

    def upsert_researched(self, company_id, data, **kwargs):
        domain = data.get('target_domain')
        existing = next((r for r in self.rows if domain and r.get('target_domain') == domain), None)
        if existing:
            return {**existing, '_already_known': True}
        row = {**data, 'id': str(uuid4()), 'company_id': company_id,
               'company_name': data.get('company'), 'notes': data.get('why_fit'), 'status': 'researched'}
        self.rows.append(row)
        return row

    def list_for_company(self, company_id, **kwargs):
        return self.rows

    def update(self, lead_id, company_id, patch_data):
        row = next(r for r in self.rows if r['id'] == lead_id)
        row.update(patch_data)
        return row

    def advance_stage(self, lead_id, company_id, stage, **kwargs):
        self.update(lead_id, company_id, {'status': stage})
        return {'ok': True}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--company-id', required=True)
    parser.add_argument('--output', default='storage/live-sales-jordan.json')
    args = parser.parse_args()
    from app.db.client import supabase
    from app.agents.sales.sdr import SalesDevelopmentRep
    from app.repositories.integration_repository import IntegrationRepository
    from app.repositories.agent_repository import AgentRepository

    report = {'scope': 'workspace health reads kept local; public website fetches + real model; isolated lead writes', 'checks': []}
    start = time.monotonic()
    try:
        company = supabase.table('companies').select('id,name').eq('id', args.company_id).execute().data
        if not company:
            raise RuntimeError('Workspace not found')
        all_nodes = AgentRepository().get_all_by_company(args.company_id)
        nodes = [n for n in all_nodes
                 if n.get('role') in ('sales_development_rep', 'sdr')]
        report['workspace'] = company[0]['name']
        report['sales_jordan_nodes'] = len(nodes)
        roles = {'sales_director', 'sales_development_rep', 'outreach_specialist',
                 'account_executive', 'sales_analyst'}
        sales_nodes = [n for n in all_nodes if n.get('role') in roles]
        report['sales_agents'] = [{k: n.get(k) for k in
                                  ('id', 'name', 'role', 'parent_id', 'node_type', 'department_id')}
                                 for n in sales_nodes]
        if sales_nodes:
            directors = [n for n in sales_nodes if n['role'] == 'sales_director']
            hierarchy_ok = (len(sales_nodes) == 5 and len(directors) == 1
                            and {n['role'] for n in sales_nodes} == roles
                            and directors[0].get('node_type') == 'director'
                            and all(n.get('parent_id') == directors[0]['id']
                                    and n.get('department_id') == directors[0].get('department_id')
                                    and n.get('node_type') == 'specialist'
                                    for n in sales_nodes if n['role'] != 'sales_director'))
            report['checks'].append({'check': 'five Sales agents and reporting hierarchy',
                                     'status': 'passed' if hierarchy_ok else 'failed'})
            from app.agents.registry import agent_for
            runtime_checks = []
            for n in sales_nodes:
                instance = agent_for(args.company_id, n)
                tool_names = [t['function']['name'] for t in instance._extra_tools()]
                expected = {'sales_development_rep': {'build_lead_list', 'qualify_leads', 'find_contacts'},
                            'outreach_specialist': {'configure_sales_automation', 'sales_automation_status'}}
                runtime_checks.append(expected.get(n['role'], set()).issubset(tool_names)
                                      and 'integrations' in (n.get('capabilities') or []))
            report['checks'].append({'check': 'installed agent runtime and tool availability',
                                     'status': 'passed' if all(runtime_checks) else 'failed'})
            from app.services.workflow.workflow_service import WorkflowService
            workflows = WorkflowService().list_templates(args.company_id, sales_nodes[0]['department_id'])
            report['sales_workflow_count'] = len(workflows)
            report['checks'].append({'check': 'five Sales workflows available',
                                     'status': 'passed' if len(workflows) == 5 else 'failed'})
        accounts = IntegrationRepository().get_by_company(args.company_id)
        report['integrations'] = [{'provider': r['provider'], 'status': r.get('status')}
                                  for r in accounts if r['provider'] in ('gmail', 'apollo', 'hunter')]
        report['contact_enrichment_connected'] = any(
            r['provider'] in ('apollo', 'hunter') and r.get('status') == 'connected' for r in accounts)
        report['requested_sender_connected'] = any(
            r['provider'] == 'gmail' and r.get('status') == 'connected'
            and 'rahulmittal.768@gmail.com' in [str(a).lower() for a in (r.get('config') or {}).get('addresses', [])]
            for r in accounts)
        for table in ('leads', 'sales_automation', 'sales_enrollments'):
            try:
                supabase.table(table).select('id' if table != 'sales_automation' else 'company_id').limit(1).execute()
                report['checks'].append({'check': f'{table} schema', 'status': 'passed'})
            except Exception as exc:
                report['checks'].append({'check': f'{table} schema', 'status': 'blocked', 'error_type': type(exc).__name__})
        report['checks'].append({'check': 'sales Jordan configured', 'status': 'passed' if nodes else 'blocked'})
        import httpx
        sources = []
        for url in ('https://www.zoho.com/aboutus.html', 'https://www.freshworks.com/company/'):
            response = httpx.get(url, timeout=30, follow_redirects=True)
            response.raise_for_status()
            parser = PublicText()
            parser.feed(response.text)
            sources.append({'url': url, 'text': ' '.join(parser.parts)[:5000]})
        report['public_sources'] = [s['url'] for s in sources]
        report['checks'].append({'check': 'live public website fetch', 'status': 'passed'})
        agent = SalesDevelopmentRep.__new__(SalesDevelopmentRep)
        agent.company_id = 'public-sales-probe'
        agent.node = {'id': 'public-probe', 'role': 'sales_development_rep', 'name': 'Jordan'}
        agent._search = SimpleNamespace(search=lambda *a, **k: {
            'results': '\n'.join(s['url'] + '\n' + s['text'] for s in sources),
            'items': sources})
        agent._llm_json_ctx = lambda instruction, evidence='', **kw: agent.llm_json(
            instruction, evidence, max_tokens=kw.get('max_tokens', 2400))
        agent._attach_warm_paths = lambda leads: []
        agent._routes_in = lambda leads: {}
        agent._task = 'Find three Indian B2B SaaS companies for sales prospect research; do not contact anyone.'
        agent._publish_table = lambda *a, **k: None
        agent._auto_save = lambda *a, **k: None
        repo = ProbeLeads()
        with patch('app.repositories.lead_repository.LeadRepository', return_value=repo):
            result, _ = agent._build_lead_list({'segment': 'Indian-origin B2B SaaS companies in the supplied public sources', 'count': '2'})
            report['lead_research'] = result
            report['checks'].append({'check': 'live lead research', 'status': 'passed' if result.get('success') and repo.rows else 'failed'})
            if repo.rows:
                scored, _ = agent._qualify_leads({})
                report['qualification'] = scored
                report['checks'].append({'check': 'live qualification and isolated writeback',
                                         'status': 'passed' if scored.get('scores_saved', 0) == len(repo.rows) else 'failed'})
                verified_count = sum(r.get('qualification', {}).get('verdict') == 'qualified' for r in repo.rows)
                report['checks'].append({'check': 'qualification count matches saved verdicts',
                                         'status': 'passed' if scored.get('qualified_count') == verified_count else 'failed'})
        report['isolated_leads'] = repo.rows
    except Exception as exc:
        report['checks'].append({'check': 'live probe', 'status': 'blocked',
                                 'error_type': type(exc).__name__, 'message': str(exc)[:250]})
    report['elapsed_seconds'] = round(time.monotonic() - start, 1)
    out = ROOT / args.output
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    print(json.dumps({'checks': report['checks'], 'elapsed_seconds': report['elapsed_seconds'], 'report': str(out)}), flush=True)
    return 1 if any(c['status'] != 'passed' for c in report['checks']) else 0


if __name__ == '__main__':
    raise SystemExit(main())
