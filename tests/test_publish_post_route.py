"""Clicking Publish on an X preview records the post as an approval, approves it as the clicker, and
runs the normal publisher. Nothing here reaches X: the approval service is a stand-in."""
import json
from types import SimpleNamespace

from app.api.v1 import approval_controller as ctl
from app.schemas.approval_schema import PublishPostRequest

AUTH = {"user_id": "u1", "session": {"active_company_id": "co"}}


def _body(**kw):
    base = {"platform": "twitter", "post_copy": "Rain won't slow you down."}
    return PublishPostRequest(**{**base, **kw})


def _json(resp):
    return json.loads(resp.body)


class FakeApprovals:
    def __init__(self, result=None):
        self.requested, self.reviewed = [], []
        self.result = result or {"status": "approved", "execution_result": {"status": "published", "link": "https://x.com/i/status/1"}}

    def request_approval(self, **kw):
        self.requested.append(kw)
        return {"id": "ap1"}

    def review_approval(self, approval_id, company_id, status, feedback, **kw):
        self.reviewed.append((approval_id, company_id, status, kw.get("reviewer_id")))
        return self.result


def _use(monkeypatch, fake):
    monkeypatch.setattr(ctl, "container", SimpleNamespace(approval=fake))


def test_publishing_records_an_approval_and_approves_it_as_the_clicker(monkeypatch):
    fake = FakeApprovals(); _use(monkeypatch, fake)
    out = ctl.publish_post(_body(), AUTH, {})
    data = _json(out)["data"] if hasattr(out, "body") else out["data"]
    assert data["approval_id"] == "ap1" and data["approval"]["execution_result"]["status"] == "published"
    sent = fake.requested[0]
    assert sent["type"] == "social_post" and sent["payload"]["publish_now"] is True
    assert sent["payload"]["platform"] == "twitter" and sent["payload"]["company_id"] == "co"
    assert fake.reviewed == [("ap1", "co", "approved", "u1")]


def test_only_x_can_be_published_from_here(monkeypatch):
    fake = FakeApprovals(); _use(monkeypatch, fake)
    out = ctl.publish_post(_body(platform="instagram"), AUTH, {})
    assert out.status_code == 400 and fake.requested == []


def test_an_empty_or_overlong_post_is_refused_before_anything_is_recorded(monkeypatch):
    fake = FakeApprovals(); _use(monkeypatch, fake)
    assert ctl.publish_post(_body(post_copy="   "), AUTH, {}).status_code == 400
    too_long = ctl.publish_post(_body(post_copy="x" * 281), AUTH, {})
    assert too_long.status_code == 400 and "281" in _json(too_long)["message"]
    assert fake.requested == []


def test_x_402_and_429_are_explained_not_quoted():
    from app.services.social.x_service import _api_error
    r402 = SimpleNamespace(status_code=402, json=lambda: {"title": "CreditsDepleted"})
    r429 = SimpleNamespace(status_code=429, json=lambda: {"title": "Too Many Requests"})
    assert "no API credits" in _api_error(r402) and "console.x.com" in _api_error(r402)
    assert "Wait a little" in _api_error(r429)
    assert _api_error(SimpleNamespace(status_code=403, json=lambda: {"detail": "Forbidden scope"})).startswith("X returned 403")
