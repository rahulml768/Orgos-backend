"""Recovery receipts keep returned work through failed status and delivery writes."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.services.company import initiative_step_receipts as receipts


class _Database:
    def __init__(self):
        self.rows = {}
        self.fail_write = False
        self.fail_read = False
        self.fail_exception = False
        self.before_update = None
        self.writes = []

    def table(self, table):
        assert table == "department_signals"
        return _Query(self)


class _Query:
    def __init__(self, db):
        self.db = db
        self.filters = []
        self.operation = "read"
        self.patch = None
        self.maximum = None

    def select(self, fields):
        return self

    def eq(self, key, value):
        self.filters.append((key, {value}))
        return self

    def in_(self, key, values):
        self.filters.append((key, set(values)))
        return self

    def order(self, column, desc=False):
        return self

    def limit(self, maximum):
        self.maximum = maximum
        return self

    def upsert(self, row, *, on_conflict, ignore_duplicates):
        assert on_conflict == "id" and ignore_duplicates
        self.operation, self.patch = "insert", deepcopy(row)
        return self

    def update(self, patch):
        self.operation, self.patch = "update", deepcopy(patch)
        return self

    def execute(self):
        if self.db.fail_exception:
            raise OSError("database unavailable")
        if self.operation == "read" and self.db.fail_read:
            raise OSError("receipt read unavailable")
        if self.operation != "read":
            self.db.writes.append(list(self.filters))
            if self.db.fail_write:
                return SimpleNamespace(data=[])
        if self.operation == "insert":
            if self.patch["id"] in self.db.rows:
                return SimpleNamespace(data=[])
            self.patch["created_at"] = "2026-10-06T00:00:00+00:00"
            self.db.rows[self.patch["id"]] = self.patch
            return SimpleNamespace(data=[deepcopy(self.patch)])
        if self.operation == "update" and self.db.before_update:
            callback, self.db.before_update = self.db.before_update, None
            callback()
        def value(row, key):
            if key == "payload->>live_test":
                return str(row.get("payload", {}).get("live_test")).lower()
            return row.get(key)
        matching = [row for row in self.db.rows.values()
                    if all(value(row, key) in allowed for key, allowed in self.filters)]
        if self.operation == "update":
            for row in matching:
                row.update(self.patch)
        return SimpleNamespace(data=deepcopy(matching[:self.maximum]))


@pytest.fixture
def db(monkeypatch):
    database = _Database()
    monkeypatch.setattr(receipts, "DepartmentSignalRepository",
                        lambda: SimpleNamespace(_db=database))
    return database


COMPANY = {"id": "company-a"}
STEP = {"id": "step-a", "initiative_id": "plan-a", "team": "Sales",
        "claim_updated_at": "2026-10-06T00:00:00+00:00"}
RESULT = {"status": "done", "team": {"sections": "The actual returned draft.", "files": []}}


def _save():
    return receipts.save(COMPANY, STEP, RESULT, [{"title": "Review draft"}], [STEP])


def test_result_is_saved_immutably_once_per_company_step_and_claim(db):
    output = deepcopy(RESULT)
    saved = receipts.save(COMPANY, STEP, output, [], [STEP])
    output["team"]["sections"] = "changed after save"
    committed = receipts.mark_committed(saved, COMPANY["id"])
    again = receipts.save(COMPANY, STEP, output, [], [])
    assert again == committed
    assert again["payload"]["result"]["team"]["sections"] == RESULT["team"]["sections"]
    assert again["payload"]["beside"] is True
    assert again["payload"]["report_status"] == "pending"
    reclaimed = receipts.save(COMPANY, {**STEP, "claim_updated_at": "new-claim"}, output, [], [])
    tenant = receipts.save({"id": "company-b"}, STEP, output, [], [])
    assert len({saved["id"], reclaimed["id"], tenant["id"]}) == 3


def test_pending_work_survives_until_commit_and_founder_delivery(db):
    saved = _save()
    assert receipts.pending(COMPANY["id"]) == [saved]
    committed = receipts.mark_committed(saved, COMPANY["id"])
    assert receipts.pending(COMPANY["id"])[0]["outcome"] == "committed"
    reported = receipts.mark_reported(committed, COMPANY["id"], {"chat": True})
    assert reported["payload"]["report_status"] == "reported"
    assert reported["payload"]["delivery"] == {"chat": True}
    assert receipts.pending(COMPANY["id"]) == []


def test_live_probe_receipts_are_not_picked_up_by_background_workers(db):
    receipts.save(COMPANY, {**STEP, "live_test": True}, RESULT, [], [])
    assert receipts.pending(COMPANY["id"]) == []


def test_failed_recovery_cycles_behind_other_pending_work(db):
    first = receipts.save(COMPANY, STEP, RESULT, [], [])
    second = receipts.save(COMPANY, {**STEP, "id": "another-step"}, RESULT, [], [])
    assert receipts.pending(COMPANY["id"])[0]["id"] == first["id"]
    receipts.note_attempt(first, COMPANY["id"])
    assert [r["id"] for r in receipts.pending(COMPANY["id"])] == [second["id"], first["id"]]


def test_receipts_with_superseded_claims_leave_recovery_queue(db):
    saved = _save()
    superseded = receipts.mark_superseded(saved, COMPANY["id"], "A new worker owns the step")
    assert superseded["outcome"] == "superseded"
    assert superseded["payload"]["report_status"] == "superseded"
    assert superseded["payload"]["result"] == RESULT
    assert receipts.pending(COMPANY["id"]) == []


def test_receipts_are_tenant_scoped_and_ignore_other_signal_kinds(db):
    saved = _save()
    receipts.save({"id": "company-b"}, STEP, RESULT, [], [])
    db.rows["different-kind"] = {**saved, "id": "different-kind", "kind": "MARKETING_WEEKLY_REVIEW"}
    assert receipts.pending(COMPANY["id"]) == [saved]
    with pytest.raises(receipts.ReceiptWriteFailed, match="different company"):
        receipts.mark_committed(saved, "company-b")
    receipts.mark_committed(saved, COMPANY["id"])
    assert ("company_id", {COMPANY["id"]}) in db.writes[-1]
    assert ("kind", {receipts.KIND}) in db.writes[-1]


def test_empty_result_write_raises_instead_of_claiming_artifacts_saved(db):
    db.fail_write = True
    with pytest.raises(receipts.ReceiptWriteFailed, match="not saved"):
        _save()
    assert not db.rows


def test_failed_lifecycle_write_keeps_original_recovery_receipt(db):
    saved = _save()
    db.fail_write = True
    with pytest.raises(receipts.ReceiptWriteFailed, match="state was not saved"):
        receipts.mark_committed(saved, COMPANY["id"])
    assert receipts.pending(COMPANY["id"]) == [saved]
    db.fail_exception = True
    with pytest.raises(OSError, match="database unavailable"):
        receipts.mark_committed(saved, COMPANY["id"])


def test_read_outage_is_not_confused_with_an_empty_recovery_queue(db):
    _save()
    db.fail_read = True
    with pytest.raises(OSError, match="receipt read unavailable"):
        receipts.pending(COMPANY["id"])


def test_stale_receipt_cannot_regress_reported_work_to_pending(db):
    saved = _save()
    committed = receipts.mark_committed(saved, COMPANY["id"])
    reported = receipts.mark_reported(committed, COMPANY["id"], {"chat": True})
    with pytest.raises(receipts.ReceiptWriteFailed, match="reported to committed"):
        receipts.mark_committed(saved, COMPANY["id"])
    assert receipts.mark_reported(saved, COMPANY["id"]) == reported
    assert db.rows[saved["id"]] == reported


def test_concurrent_terminal_transition_cannot_be_overwritten(db):
    saved = _save()
    committed = receipts.mark_committed(saved, COMPANY["id"])
    db.before_update = lambda: db.rows[saved["id"]].update(outcome="superseded")
    with pytest.raises(receipts.ReceiptWriteFailed, match="state was not saved"):
        receipts.mark_reported(committed, COMPANY["id"], {"chat": True})
    assert db.rows[saved["id"]]["outcome"] == "superseded"
