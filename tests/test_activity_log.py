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


class Chain:
    """Just enough of the query builder: select/eq/lt/order/limit/execute over fixed rows."""

    def __init__(self, rows):
        self.rows, self._limit = list(rows), None

    def select(self, *_a, **_k): return self
    def eq(self, col, val):
        self.rows = [r for r in self.rows if r.get(col) == val]
        return self
    def lt(self, col, val):
        self.rows = [r for r in self.rows if str(r.get(col)) < str(val)]
        return self
    def order(self, col, desc=False):
        self.rows.sort(key=lambda r: str(r.get(col)), reverse=desc)
        return self
    def limit(self, n):
        self._limit = n
        return self
    def execute(self):
        class R: pass
        r = R()
        r.data = self.rows[: self._limit] if self._limit else self.rows
        return r


def test_the_feed_reads_the_log_newest_first_and_filters_by_tab(monkeypatch):
    log_rows = [
        {"id": "1", "company_id": "c1", "action": "task_created", "actor_name": "Blake", "actor_type": "agent",
         "entity_title": "Post", "department_id": None, "metadata": {}, "created_at": "2026-11-10T10:00:00+00:00"},
        {"id": "2", "company_id": "c1", "action": "onboarding_completed", "actor_name": "You", "actor_type": "human",
         "entity_title": "Acme", "department_id": None, "metadata": {}, "created_at": "2026-11-10T12:00:00+00:00"},
        {"id": "3", "company_id": "other", "action": "task_created", "actor_name": "X", "actor_type": "agent",
         "entity_title": "Not mine", "department_id": None, "metadata": {}, "created_at": "2026-11-10T13:00:00+00:00"},
    ]

    class Db:
        def table(self, name):
            return Chain(log_rows if name == "activity_log" else [])

    monkeypatch.setattr(workspace_activity, "supabase", Db())
    everything = workspace_activity.feed("c1")
    assert [e["id"] for e in everything["events"]] == ["2", "1"]          # newest first, own company only
    assert everything["events"][0]["verb"] == "finished setting up"
    tasks = workspace_activity.feed("c1", kind="task")
    assert [e["id"] for e in tasks["events"]] == ["1"]
    assert workspace_activity.feed("c1", before="2026-11-10T11:00:00+00:00")["events"][0]["id"] == "1"


def test_an_entry_names_the_person_and_knows_where_it_leads():
    from app.services.company.initiative_runner import first_maker
    assert first_maker(["Cora (content lead), Marketing"]) == ("Cora", "content lead")
    assert first_maker(["Marketing"]) == ("Marketing", None) and first_maker([]) == (None, None)
    step = activity_log.to_event({
        "id": "e", "created_at": "2026-11-11T10:00:00+00:00", "action": "step_completed",
        "actor_name": "Cora", "actor_type": "agent", "entity_type": "step", "entity_id": "s1",
        "entity_title": "Write the CTA", "department_id": None,
        "metadata": {"role": "content lead", "department": "Marketing", "work_task_id": "t9"},
    }, {})
    assert (step["actor"], step["role"], step["department"], step["link"]) == \
        ("Cora", "content lead", "Marketing", "/work/t9")
    assert activity_log.link_for("step", "s", {"session_id": "chat1"}) == "/chat/chat1"
    assert activity_log.link_for("task", "t1", {}) == "/work/t1"
    # Straight into the file when we know which one; the list when we do not.
    assert activity_log.link_for("document", "d", {}) == "/documents?doc=d"
    assert activity_log.link_for("document", None, {}) == "/documents"
    assert activity_log.link_for("playbook", None, {}) == "/playbook"
    assert activity_log.link_for("nothing", None, {}) is None


def test_one_piece_of_work_in_two_formats_is_one_activity_entry(monkeypatch):
    from app.services.content.document_service import DocumentService
    recorded = []
    monkeypatch.setattr(activity_log, "record", lambda *a, **k: recorded.append(k))

    class Docs:
        def create_generated(self, *a, **k):
            return {"id": f"d{len(recorded)}"}

    svc = DocumentService.__new__(DocumentService)
    svc._docs = Docs()
    files = [{"name": "copy.html", "url": "/x/copy.html", "title": "Ad copy", "format": "html"},
             {"name": "copy.xlsx", "url": "/x/copy.xlsx", "title": "Ad copy", "format": "xlsx"}]
    assert svc.register_deliverables("c1", files, made_by="Cody", role="copywriter") == 2
    assert len(recorded) == 1
    assert recorded[0]["actor_name"] == "Cody" and recorded[0]["metadata"] == {"role": "copywriter"}
