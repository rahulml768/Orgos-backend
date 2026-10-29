"""Sign in with Google: the cross-site parts that must not be trusted blindly."""
import pytest

from app.core.exceptions import AppException
from app.services.company import google_signin as g


def test_state_round_trips_for_the_browser_that_started_it():
    state = g.make_state("nonce-1", "/dashboard")
    assert g.read_state(state, "nonce-1")["next"] == "/dashboard"


def test_a_callback_from_another_browser_is_refused():
    state = g.make_state("nonce-1", "")
    with pytest.raises(AppException):
        g.read_state(state, "someone-elses-nonce")
    with pytest.raises(AppException):
        g.read_state(state, None)


def test_a_forged_or_tampered_state_is_refused():
    state = g.make_state("nonce-1", "")
    body, sig = state.rsplit(".", 1)
    with pytest.raises(AppException):
        g.read_state(body + "." + "0" * len(sig), "nonce-1")
    with pytest.raises(AppException):
        g.read_state("garbage", "nonce-1")


def test_an_expired_state_is_refused(monkeypatch):
    state = g.make_state("nonce-1", "")
    monkeypatch.setattr(g.time, "time", lambda: 10 ** 12)
    with pytest.raises(AppException):
        g.read_state(state, "nonce-1")


def test_next_only_ever_names_a_path_on_this_site():
    assert g.safe_next("/chat") == "/chat"
    assert g.safe_next("//evil.example/x") == ""
    assert g.safe_next("https://evil.example") == ""
    assert g.safe_next(None) == ""


def test_an_unverified_google_email_is_not_accepted(monkeypatch):
    state = g.make_state("n", "")
    monkeypatch.setattr(g, "_profile_from_code", lambda code: {"email": "a@b.com", "email_verified": False})
    with pytest.raises(AppException):
        g.finish("code", state, "n")


def test_a_verified_email_signs_in_through_the_auth_service(monkeypatch):
    state = g.make_state("n", "/chat")
    monkeypatch.setattr(g, "_profile_from_code", lambda code: {
        "email": "Founder@Example.com", "email_verified": True, "given_name": "Fa", "family_name": "Under"})
    seen = {}
    from app.core.container import container
    monkeypatch.setattr(container.auth, "sign_in_with_google",
                        lambda **kw: seen.update(kw) or {"access_token": "t"})
    result, nxt = g.finish("code", state, "n")
    assert result == {"access_token": "t"} and nxt == "/chat"
    assert seen == {"email": "founder@example.com", "first_name": "Fa", "last_name": "Under"}


def test_start_sends_the_browser_to_google_with_a_signed_state(monkeypatch):
    monkeypatch.setattr(g, "CLIENT_ID", "cid")
    monkeypatch.setattr(g, "CLIENT_SECRET", "secret")
    url, nonce = g.start("/dashboard")
    assert url.startswith("https://accounts.google.com/") and "client_id=cid" in url
    assert "openid+email+profile" in url and nonce
    state = url.split("state=")[1].split("&")[0].replace("%2E", ".")
    assert g.read_state(state, nonce)["next"] == "/dashboard"


def test_it_is_off_without_a_client(monkeypatch):
    monkeypatch.setattr(g, "CLIENT_ID", "")
    with pytest.raises(AppException):
        g.start("")


class _Repo:
    def __init__(self, found=None):
        self.found = found

    def find_by_email(self, email):
        return self.found

    def get_active_session(self, user_id):
        return {"active_company_id": "c1", "companies": {"onboarding_completed": True}}


def _service(found):
    from app.services.company.auth_service import AuthService
    svc = AuthService.__new__(AuthService)
    svc._user_repo = _Repo(found)
    svc._session_repo = _Repo(found)
    svc._invites = None
    return svc


def test_an_existing_account_is_entered_without_a_password(monkeypatch):
    svc = _service({"id": "u1", "email": "a@b.com", "password_hash": "x", "first_name": "A"})
    out = svc.sign_in_with_google("a@b.com")
    assert out["access_token"] and out["has_workspace"] is True
    assert "password_hash" not in out["user"]


def test_a_new_person_gets_an_account_with_a_password_nobody_knows(monkeypatch):
    svc = _service(None)
    seen = {}
    monkeypatch.setattr(svc, "signup", lambda **kw: seen.update(kw) or {"access_token": "t"})
    assert svc.sign_in_with_google("new@b.com", "N", "P") == {"access_token": "t"}
    assert seen["email"] == "new@b.com" and len(seen["password"]) >= 32 and seen["first_name"] == "N"
