"""Comments on a piece of work: only on work the person can open, trimmed and bounded, deleted only by
their author."""
import json
from types import SimpleNamespace

from app.api.v1 import workspace_controller as ctl
from app.schemas.workspace_schema import WorkspaceCommentRequest

AUTH = {"user_id": "u1", "session": {"active_company_id": "co", "workspace_access": None}}


def _json(resp):
    return json.loads(resp.body)


class FakeRepo:
    rows: list = []

    def for_task(self, company_id, task_id, limit=200):
        return [r for r in self.rows if r["company_id"] == company_id and r["task_id"] == task_id]

    def add(self, company_id, task_id, author_id, author_name, body):
        row = {"id": f"c{len(self.rows)+1}", "company_id": company_id, "task_id": task_id, "author_id": author_id,
               "author_name": author_name, "body": body, "created_at": "2026-11-14T10:00:00+00:00", "edited_at": None}
        self.rows.append(row)
        return row

    def get(self, company_id, comment_id):
        return next((r for r in self.rows if r["id"] == comment_id and r["company_id"] == company_id), None)

    def remove(self, company_id, comment_id):
        self.rows[:] = [r for r in self.rows if r["id"] != comment_id]
        return True


def _setup(monkeypatch, visible=True):
    FakeRepo.rows = []
    monkeypatch.setattr("app.repositories.work_comment_repository.WorkCommentRepository", FakeRepo)
    monkeypatch.setattr("app.repositories.user_repository.UserRepository",
                        lambda: SimpleNamespace(get_display_names=lambda ids: {"u1": "Rahul Mittal"}))
    monkeypatch.setattr(ctl, "container", SimpleNamespace(workspace=SimpleNamespace(
        get_workspace=lambda company_id, wid, rbac=None, user_id=None: {"title": "Post"} if visible else None)))


def test_a_comment_is_saved_under_the_authors_name_and_listed_as_theirs(monkeypatch):
    _setup(monkeypatch)
    out = ctl.add_comment(WorkspaceCommentRequest(content="  Looks good, ship it  "), "w1", AUTH)
    data = out["data"] if isinstance(out, dict) else _json(out)["data"]
    assert data["body"] == "Looks good, ship it" and data["author_name"] == "Rahul Mittal" and data["mine"] is True
    listed = ctl.list_comments("w1", AUTH)
    listed = listed["data"] if isinstance(listed, dict) else _json(listed)["data"]
    assert [c["body"] for c in listed] == ["Looks good, ship it"]


def test_work_the_person_cannot_open_has_no_comments_to_read_or_write(monkeypatch):
    _setup(monkeypatch, visible=False)
    assert ctl.list_comments("w1", AUTH).status_code == 404
    assert ctl.add_comment(WorkspaceCommentRequest(content="hi"), "w1", AUTH).status_code == 404


def test_empty_and_overlong_comments_are_refused(monkeypatch):
    _setup(monkeypatch)
    assert ctl.add_comment(WorkspaceCommentRequest(content="   "), "w1", AUTH).status_code == 400
    assert ctl.add_comment(WorkspaceCommentRequest(content="x" * 4001), "w1", AUTH).status_code == 400
    assert FakeRepo.rows == []


def test_only_the_author_can_delete_a_comment_and_only_on_its_own_work(monkeypatch):
    _setup(monkeypatch)
    FakeRepo.rows = [{"id": "c1", "company_id": "co", "task_id": "w1", "author_id": "u1", "author_name": "R",
                      "body": "mine", "created_at": "x", "edited_at": None},
                     {"id": "c2", "company_id": "co", "task_id": "w1", "author_id": "u2", "author_name": "S",
                      "body": "theirs", "created_at": "x", "edited_at": None}]
    assert ctl.delete_comment("w1", "c2", AUTH).status_code == 403
    assert ctl.delete_comment("other-work", "c1", AUTH).status_code == 404
    ok = ctl.delete_comment("w1", "c1", AUTH)
    assert (ok["success"] if isinstance(ok, dict) else _json(ok)["success"]) is True
    assert [r["id"] for r in FakeRepo.rows] == ["c2"]


def test_a_database_failure_is_a_plain_503_not_the_raw_error(monkeypatch):
    _setup(monkeypatch)
    class Broken(FakeRepo):
        def for_task(self, *a, **k):
            raise RuntimeError("Could not find the table 'public.work_comments' in the schema cache")
        def add(self, *a, **k):
            raise RuntimeError("PGRST205")
    monkeypatch.setattr("app.repositories.work_comment_repository.WorkCommentRepository", Broken)
    listed = ctl.list_comments("w1", AUTH)
    assert listed.status_code == 503 and "PGRST205" not in listed.body.decode() and "schema cache" not in listed.body.decode()
    assert ctl.add_comment(WorkspaceCommentRequest(content="hi"), "w1", AUTH).status_code == 503
