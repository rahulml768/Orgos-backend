"""Offline behavior checks for the company-scoped Windows Marketing worker."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest


WORKER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "run_marketing_automation.py"
COMPANY_ID = "00000000-0000-4000-8000-000000000001"


@pytest.fixture
def worker():
    spec = importlib.util.spec_from_file_location("marketing_runtime_under_test", WORKER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def services(monkeypatch, worker):
    """Replace every lazy service import, so tests cannot reach a live database."""
    company = {"id": COMPANY_ID, "name": "Offline marketing test"}
    department = {"id": "marketing", "name": "Marketing", "status": "active"}
    company_repo = SimpleNamespace(get_by_id=Mock(return_value=company))
    department_repo = SimpleNamespace(get_by_company=Mock(return_value=[department]))
    guardrails = SimpleNamespace(get_guardrails=Mock(return_value={"monitoring_enabled": True}))
    review = SimpleNamespace(run=Mock(return_value="reviewed"))
    missions = SimpleNamespace(run_for_company=Mock(return_value={"done": 1, "failed": 0}))
    charter = Mock(return_value="marketing-charter")
    dependencies = {
        "app.repositories.company_repository": {"CompanyRepository": lambda: company_repo},
        "app.repositories.department_repository": {"DepartmentRepository": lambda: department_repo},
        "app.services.company.guardrail_service": {"GuardrailService": lambda: guardrails},
        "app.services.company.initiative_runner": {"InitiativeRunner": lambda: missions},
        "app.services.departments.charters": {"charter_for": charter},
        "app.services.departments.loop": {"DepartmentLoop": lambda: "department-loop"},
        "app.services.departments.marketing": {"MarketingLoop": lambda loop: review},
    }
    for name, attributes in dependencies.items():
        stub = ModuleType(name)
        stub.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, stub)
    snapshot = Mock(return_value={"mission_steps": [], "next_pending_date": "2026-10-07"})
    monkeypatch.setattr(worker, "snapshot", snapshot)
    return SimpleNamespace(company=company, department=department, company_repo=company_repo,
                           department_repo=department_repo, guardrails=guardrails,
                           review=review, missions=missions, charter=charter, snapshot=snapshot)


@pytest.mark.parametrize("gate", ["monitoring_disabled", "inactive", "temporary", "absent"])
def test_disabled_monitoring_or_unavailable_department_executes_no_employees(
    worker, services, tmp_path, gate
):
    if gate == "monitoring_disabled":
        services.guardrails.get_guardrails.return_value = {"monitoring_enabled": False}
    elif gate == "inactive":
        services.department["status"] = "inactive"
    elif gate == "temporary":
        services.department["is_temporary"] = True
    else:
        services.department_repo.get_by_company.return_value = [
            {"name": "Sales", "status": "active"}
        ]
    status_path = tmp_path / "status.json"

    report = worker.run_tick(COMPANY_ID, status_path)

    assert report["status"] == "skipped"
    assert report["completed_at"]
    assert json.loads(status_path.read_text(encoding="utf-8")) == report
    services.review.run.assert_not_called()
    services.missions.run_for_company.assert_not_called()
    services.snapshot.assert_not_called()


def test_active_worker_runs_only_marketing_for_the_requested_company(worker, services, tmp_path):
    report = worker.run_tick(COMPANY_ID, tmp_path / "status.json")

    assert report["status"] == "ok"
    services.review.run.assert_called_once()
    assert services.review.run.call_args.args[:4] == (
        services.company, services.department, "marketing-charter", {"monitoring_enabled": True}
    )
    services.missions.run_for_company.assert_called_once_with(
        COMPANY_ID, company=services.company, limit=1, department="Marketing"
    )
    assert report["requested_limit"] == 1
    assert report["work"] == {"done": 1, "failed": 0}
    assert report["next_pending_date"] == "2026-10-07"


@pytest.mark.parametrize("failure", ["failed", "no_director", RuntimeError("review unavailable")])
def test_review_failure_does_not_suppress_due_mission_work(worker, services, tmp_path, failure):
    if isinstance(failure, Exception):
        services.review.run.side_effect = failure
    else:
        services.review.run.return_value = failure
    status_path = tmp_path / "status.json"

    report = worker.run_tick(COMPANY_ID, status_path)

    services.missions.run_for_company.assert_called_once_with(
        COMPANY_ID, company=services.company, limit=1, department="Marketing"
    )
    services.snapshot.assert_called_once_with(services.company)
    assert report["status"] == "failed"
    assert report["phase"] == "finished"
    assert report["work"]["done"] == 1
    assert report["errors"] and report["errors"][0].startswith("Marketing review:")
    assert json.loads(status_path.read_text(encoding="utf-8")) == report


def test_mission_failure_still_records_review_and_final_state(worker, services, tmp_path):
    services.missions.run_for_company.side_effect = RuntimeError("employee failed")

    report = worker.run_tick(COMPANY_ID, tmp_path / "status.json")

    assert report["review"] == "reviewed"
    assert report["status"] == "failed"
    assert report["phase"] == "finished"
    assert report["errors"] == ["Marketing work: RuntimeError: employee failed"]
    services.snapshot.assert_called_once()


def test_missing_workspace_never_runs_a_review_or_mission(worker, services, tmp_path):
    services.company_repo.get_by_id.return_value = None

    with pytest.raises(ValueError, match="Workspace not found"):
        worker.run_tick(COMPANY_ID, tmp_path / "status.json")

    services.review.run.assert_not_called()
    services.missions.run_for_company.assert_not_called()


@pytest.mark.parametrize("limit", [1, 4, 5])
def test_requested_batch_limit_reaches_marketing_runner_and_saved_status(
    worker, services, tmp_path, limit
):
    status_path = tmp_path / "status.json"

    report = worker.run_tick(COMPANY_ID, status_path, limit=limit)

    services.missions.run_for_company.assert_called_once_with(
        COMPANY_ID, company=services.company, limit=limit, department="Marketing"
    )
    assert report["requested_limit"] == limit
    assert json.loads(status_path.read_text(encoding="utf-8"))["requested_limit"] == limit


@pytest.mark.parametrize("limit", [-1, 0, 6, 1.5, True])
def test_invalid_batch_limit_runs_no_services_and_writes_no_status(
    worker, services, tmp_path, limit
):
    status_path = tmp_path / "status.json"

    with pytest.raises(ValueError, match="integer from 1 to 5"):
        worker.run_tick(COMPANY_ID, status_path, limit=limit)

    services.company_repo.get_by_id.assert_not_called()
    services.review.run.assert_not_called()
    services.missions.run_for_company.assert_not_called()
    assert not status_path.exists()


def test_cli_forwards_requested_batch_limit(worker, monkeypatch, tmp_path):
    run_tick = Mock(return_value={"status": "ok"})
    monkeypatch.setattr(worker, "ROOT", tmp_path)
    monkeypatch.setattr(worker, "run_tick", run_tick)
    monkeypatch.setattr(sys, "argv", [str(WORKER_PATH), "--company-id", COMPANY_ID,
                                    "--limit", "4"])
    monkeypatch.chdir(tmp_path)

    assert worker.main() == 0

    run_tick.assert_called_once_with(
        COMPANY_ID, tmp_path / "storage" / "marketing-automation" / COMPANY_ID / "status.json",
        limit=4,
    )


@pytest.mark.parametrize("limit", ["0", "6", "not-a-number"])
def test_cli_rejects_invalid_batch_limit_before_loading_services(limit):
    result = subprocess.run(
        [sys.executable, str(WORKER_PATH), "--company-id", COMPANY_ID, "--limit", limit],
        capture_output=True, text=True, timeout=15,
    )

    assert result.returncode == 2
    assert "--limit" in result.stderr


def _subprocess_lock(lock_path):
    # Importing the worker alone does not import repositories or employee services.
    script = """
import importlib.util
from pathlib import Path
import sys
spec = importlib.util.spec_from_file_location('lock_probe', sys.argv[1])
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
with worker.single_instance(Path(sys.argv[2])) as acquired:
    print('acquired' if acquired else 'duplicate')
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(WORKER_PATH), str(lock_path)],
        capture_output=True, text=True, timeout=15, check=True,
    )
    return result.stdout.strip()


def test_os_lock_excludes_a_separate_process_and_releases_on_normal_exit(worker, tmp_path):
    lock_path = tmp_path / "workspace" / "worker.lock"

    with worker.single_instance(lock_path) as acquired:
        assert acquired is True
        assert _subprocess_lock(lock_path) == "duplicate"

    assert _subprocess_lock(lock_path) == "acquired"


def test_os_lock_releases_after_worker_exception(worker, tmp_path):
    lock_path = tmp_path / "worker.lock"

    with pytest.raises(RuntimeError, match="worker crashed"):
        with worker.single_instance(lock_path) as acquired:
            assert acquired is True
            raise RuntimeError("worker crashed")

    assert _subprocess_lock(lock_path) == "acquired"
