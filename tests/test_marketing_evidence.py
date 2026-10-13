from app.services.departments.marketing_evidence import summary, file_links, has_work
from app.services.company.briefing_service import BriefingService


def test_blocked_steps_show_actual_reason_without_claiming_finished_or_asking_founder():
    record = {'missions': [{'steps': [{'owner': 'Marketing', 'status': 'blocked', 'title': 'Competitor dossier',
        'stuck_because': 'Required Markdown report with sources is missing.',
        'returned': {'when': 'today 09:00', 'files': ['claimed.md']}}]}]}
    text = summary(record)
    assert 'Required Markdown report with sources is missing.' in text
    assert 'prepared work' not in text and 'needs your decision' not in text


def test_prepared_files_and_founder_asks_are_distinct_and_sales_is_excluded():
    record = {'missions': [{'steps': [
        {'owner': 'Marketing', 'status': 'done', 'title': 'Blog', 'returned': {'when': 'yesterday 10:00',
            'file_links': [{'name': 'blog.md', 'url': 'https://app.example/deliverable?report=x&name=blog.md'}],
            'approvals': ['Publish blog'], 'needs_founder': 'Review the claim'}},
        {'owner': 'Sales', 'status': 'blocked', 'title': 'Sales-only secret'},
    ]}]}
    text = summary(record)
    assert '[blog.md](https://app.example/' in text
    assert 'Publish blog' in text and 'Review the claim' in text
    assert 'Sales-only secret' not in text


def test_missing_or_foreign_files_do_not_get_links(tmp_path, monkeypatch):
    from app.services.content import deliverable_files
    monkeypatch.setattr(deliverable_files, 'STORAGE_ROOT', tmp_path)
    report = tmp_path / 'company-a' / 'report'
    report.mkdir(parents=True)
    (report / 'actual.md').write_text('Real work')
    artifacts = [{'report_id': 'report', 'files': [{'name': 'actual.md'}, {'name': 'missing.md'}, {'name': '../secret.md'}]}]
    links = file_links('company-a', artifacts, 'https://app.example')
    assert len(links) == 1 and links[0]['name'] == 'actual.md'
    assert '/deliverable?' in links[0]['url']
    assert file_links('company-b', artifacts, 'https://app.example') == []


def test_old_completed_work_is_not_repeated_and_historical_asks_are_not_pending():
    assert summary({'missions': [{'steps': [{'owner': 'Marketing', 'status': 'done', 'title': 'Old work',
        'returned': {'when': '5 days ago', 'needs_founder': 'Old decision'}}]}]}) == ''


def test_evidence_survives_llm_summary_and_fallback(monkeypatch):
    service = BriefingService.__new__(BriefingService)
    monkeypatch.setattr(service, '_structured_summary', lambda _: 'summary')
    monkeypatch.setattr(service, '_prior_briefing_excerpt', lambda _: '')
    monkeypatch.setattr(service, '_llm_briefing', lambda *a, **kw: 'Short morning summary')
    data = {'has_content': True, 'team': {'marketing_evidence': '*Marketing — blocked*\n- Missing file'}}
    assert service._compose('company-a', data).endswith('- Missing file')
    monkeypatch.setattr(service, '_llm_briefing', lambda *a, **kw: None)
    monkeypatch.setattr(service, '_template_briefing', lambda _: 'Fallback summary')
    assert service._compose('company-a', data).endswith('- Missing file')


def test_unanswered_marketing_question_alone_does_not_trigger_daily_mail():
    record = {'waiting_on_founder': {'department_questions': [{'department': 'Marketing', 'asks': 'Which channel?'}]}}
    assert 'Which channel?' in summary(record)
    assert has_work(record) is False
