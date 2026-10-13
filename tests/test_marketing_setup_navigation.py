import json
import pytest


@pytest.mark.parametrize('department,session_id', [('Marketing', 'setup-chat'), ('Marketing', None), ('Sales', None)])
def test_install_navigation_metadata_preserves_array_response(monkeypatch, department, session_id):
    from app.api.v1 import onboarding_controller as controller
    from app.schemas.company_schema import InstallDepartmentsRequest
    from app.services.company import growth_plan_service as growth
    calls = []
    monkeypatch.setattr(controller.container.onboarding, 'install_departments',
        lambda **kw: [{'id': 'department-id', 'name': department}])
    monkeypatch.setattr(growth, 'open_plan_thread', lambda company: calls.append(company) or session_id)
    response = controller.install_departments(InstallDepartmentsRequest(template_ids=[]),
        auth={'session': {'active_company_id': 'company-a'}}, _rbac={})
    payload = json.loads(response.body)
    assert payload['success'] is True and isinstance(payload['data'], list)
    if session_id:
        assert payload['data'][0]['setup_session_id'] == session_id
    else:
        assert 'setup_session_id' not in payload['data'][0]
    assert calls == (['company-a'] if department == 'Marketing' else [])


def test_parallel_api_and_worker_open_one_plan_thread(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from types import SimpleNamespace
    from app.services.company import growth_plan_service as growth
    sessions, messages = [], []
    fake = SimpleNamespace(
        find_by_external_ref=lambda *a: sessions[0] if sessions else None,
        create_session=lambda *a, **kw: sessions.append({'id': 'same-chat'}) or sessions[-1])
    monkeypatch.setattr(growth, '_sessions', lambda: fake)
    monkeypatch.setattr(growth, '_messages', lambda: SimpleNamespace(add=lambda *a, **kw: messages.append(a)))
    barrier = Barrier(2)
    def open_thread(_):
        barrier.wait()
        return growth.open_plan_thread('concurrent-company')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(open_thread, range(2)))
    assert results == ['same-chat', 'same-chat']
    assert len(sessions) == 1 and len(messages) == 1
