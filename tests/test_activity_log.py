"""The activity log: written when things happen, never in the way, read back as a feed."""

from app.services.company import activity_log, workspace_activity


class Table:
    def __init__(self, fail=False):
        self.rows, self.fail = [], fail

    def insert(self, row):
        self.last = row
        return self

    def execute(self):
        if self.fail:
            raise RuntimeError('relation "activity_log" does not exist')
        self.rows.append(self.last)
        return self


class Db:
    def __init__(self, table):
        self.t = table

    def table(self, name):
        assert name == "activity_log"
        return self.t


def test_a_record_carries_who_what_and_where(monkeypatch):
    table = Table()
    monkeypatch.setattr(activity_log, "supabase", Db(table))
    activity_log.record("c1", "task_created", actor_type="agent", actor_name="Blake",
                        entity_type="task", entity_id=7, entity_title="Write post", department_id="d1")
    row = table.rows[0]
    assert (row["company_id"], row["action"], row["actor_name"], row["entity_id"], row["department_id"]) == \
        ("c1", "task_created", "Blake", "7", "d1")


def test_an_unknown_action_or_missing_company_writes_nothing(monkeypatch):
    table = Table()
    monkeypatch.setattr(activity_log, "supabase", Db(table))
    activity_log.record("c1", "made_up_action")
    activity_log.record(None, "task_created")
    assert table.rows == []


def test_a_failed_write_never_raises(monkeypatch):
    # Before migration 137 has run the table does not exist: the work being logged goes on.
    monkeypatch.setattr(activity_log, "supabase", Db(Table(fail=True)))
    activity_log.record("c1", "task_created", entity_title="x")


def test_an_actor_type_outside_the_list_becomes_system(monkeypatch):
    table = Table()
    monkeypatch.setattr(activity_log, "supabase", Db(table))
    activity_log.record("c1", "task_created", actor_type="robot")
    assert table.rows[0]["actor_type"] == "system"


def test_filter_tabs_cover_the_right_actions():
    assert "approval_approved" in activity_log.actions_for("approval")
    assert "task_created" not in activity_log.actions_for("approval")
    assert set(activity_log.actions_for(None)) == set(activity_log.ACTIONS)


def test_a_row_reads_back_as_a_feed_event():
    event = activity_log.to_event({
        "id": "a1", "created_at": "2026-11-10T10:00:00+00:00", "action": "task_status_changed",
        "actor_name": "Blake", "actor_type": "agent", "entity_title": "Write post", "department_id": "d1",
        "metadata": {"to": "in_progress"},
    }, {"d1": "Marketing"})
    assert event["verb"] == "changed the status of the task"
    assert event["kind"] == "task" and event["department"] == "Marketing" and event["to"] == "in progress"


def test_every_action_has_words_and_a_tab():
    for action, (verb, kind) in activity_log.ACTIONS.items():
        assert verb and kind in ("task", "approval", "team", "action"), action


def test_the_feed_falls_back_to_the_assembled_one_until_the_table_exists(monkeypatch):
    class Boom:
        def table(self, name):
            raise RuntimeError("no such table")

    monkeypatch.setattr(workspace_activity, "supabase", Boom())
    called = {}
    monkeypatch.setattr(workspace_activity, "_derived_feed",
                        lambda company_id, **kw: called.setdefault("ok", {"events": [], "next_before": None}))
    assert workspace_activity.feed("c1") == {"events": [], "next_before": None}
    assert called["ok"]
