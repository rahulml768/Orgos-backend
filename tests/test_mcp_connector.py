"""Agentra's MCP connector, end to end over HTTP: the SDK's real OAuth and MCP endpoints,
our provider and store, and a tool call - against an in-memory stand-in for Supabase.

The flow is the one Claude and ChatGPT run when a founder adds the connector:
register -> authorize -> (sign in and consent in Agentra) -> token -> call tools ->
refresh. Each step is checked for the attack it exists to stop as well as for working.
"""

import asyncio
import base64
import copy
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.core.config import FRONTEND_URL, MCP_ISSUER_URL, MCP_RESOURCE_URL
from app.mcp import oauth_provider, workspace
from app.mcp.oauth_store import OAuthStore

REDIRECT = "https://claude.ai/api/mcp/auth_callback"
USER, COMPANY = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


# ── A small in-memory PostgREST, enough for OAuthStore ─────────────────────────

class _Result:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, rows: list, op: str, payload=None, on_conflict: str = ""):
        self._rows, self._op, self._payload, self._on_conflict = rows, op, payload, on_conflict
        self._filters, self._limit = [], None

    def select(self, *_):
        return self

    def eq(self, col, val):
        self._filters.append(lambda r: str(r.get(col)) == str(val))
        return self

    # NULL compares as unknown in Postgres, so a NULL column never passes gt/lt.
    def gt(self, col, val):
        self._filters.append(lambda r: r.get(col) is not None and r.get(col) > val)
        return self

    def lt(self, col, val):
        self._filters.append(lambda r: r.get(col) is not None and r.get(col) < val)
        return self

    def in_(self, col, vals):
        vals = {str(v) for v in vals}
        self._filters.append(lambda r: str(r.get(col)) in vals)
        return self

    def is_(self, col, val):
        assert val == "null"
        self._filters.append(lambda r: r.get(col) is None)
        return self

    def limit(self, n):
        self._limit = n
        return self

    def execute(self):
        if self._op == "insert":
            self._rows.append(copy.deepcopy(self._payload))
            return _Result([copy.deepcopy(self._payload)])
        if self._op == "upsert":
            key = self._on_conflict
            self._rows[:] = [r for r in self._rows if r.get(key) != self._payload.get(key)]
            self._rows.append(copy.deepcopy(self._payload))
            return _Result([copy.deepcopy(self._payload)])
        hit = [r for r in self._rows if all(f(r) for f in self._filters)]
        if self._op == "delete":
            for r in hit:
                self._rows.remove(r)
            return _Result(copy.deepcopy(hit))
        if self._op == "update":
            for r in hit:
                r.update(self._payload)
            return _Result(copy.deepcopy(hit))
        return _Result(copy.deepcopy(hit[: self._limit] if self._limit else hit))


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def select(self, *_):
        return _Query(self._rows, "select")

    def insert(self, payload):
        return _Query(self._rows, "insert", payload)

    def upsert(self, payload, on_conflict=""):
        return _Query(self._rows, "upsert", payload, on_conflict)

    def update(self, payload):
        return _Query(self._rows, "update", payload)

    def delete(self):
        return _Query(self._rows, "delete")


class FakeDB:
    def __init__(self):
        self.tables: dict[str, list] = {}

    def table(self, name):
        return _Table(self.tables.setdefault(name, []))


# ── Fixtures ───────────────────────────────────────────────────────────────────

@pytest.fixture
def store():
    return OAuthStore(FakeDB())


@pytest.fixture
def principal(monkeypatch):
    p = workspace.Principal(user_id=USER, company_id=COMPANY, rbac={"role": "owner", "is_full_access": True},
                            profile={"email": "founder@example.com"}, company={"id": COMPANY})
    monkeypatch.setattr(workspace, "resolve", lambda u, c: p if (u, c) == (USER, COMPANY) else None)
    monkeypatch.setattr(workspace, "pending_count", lambda _p: 2)
    monkeypatch.setattr(workspace, "approvals", lambda _p, status="pending", **k: [
        {"id": "a1", "title": "Schedule email: Welcome 1", "status": status}])
    return p


def _run(store, scenario):
    """Serve the connector in-process and run one async scenario against it.

    The repo runs async code with asyncio.run rather than an async pytest plugin."""
    from app.mcp.server import asgi_app, build

    async def main():
        server = build(store)
        app = asgi_app(server)
        async with server.session_manager.run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=MCP_ISSUER_URL) as c:
                return await scenario(c)

    return asyncio.run(main())


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


async def _register(c, redirect=REDIRECT):
    return await c.post("/register", json={
        "redirect_uris": [redirect], "client_name": "Claude",
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
    })


async def _authorize(c, client_id, challenge, state="st-1"):
    r = await c.get("/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "resource": MCP_RESOURCE_URL,
    })
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    assert loc.startswith(f"{FRONTEND_URL}/connect/mcp?request=")
    return parse_qs(urlparse(loc).query)["request"][0]


async def _connect(c, store):
    """Run the whole consent flow; return (client_id, tokens)."""
    client_id = (await _register(c)).json()["client_id"]
    verifier, challenge = _pkce()
    request_id = await _authorize(c, client_id, challenge)
    back = oauth_provider.complete_consent(request_id, user_id=USER, company_id=COMPANY,
                                           allow=True, store=store)
    q = parse_qs(urlparse(back).query)
    assert back.startswith(REDIRECT) and q["state"] == ["st-1"]
    r = await c.post("/token", data={
        "grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": REDIRECT,
        "client_id": client_id, "code_verifier": verifier,
    })
    assert r.status_code == 200, r.text
    return client_id, r.json(), q["code"][0], verifier


async def _rpc(c, token, method, params=None, rid=1):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
               "MCP-Protocol-Version": "2025-06-18"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
    return await c.post("/mcp", json=body, headers=headers)


async def _initialize(c, token):
    return await _rpc(c, token, "initialize", {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"}})


# ── Discovery ──────────────────────────────────────────────────────────────────

def test_discovery_points_clients_at_our_endpoints(store, principal):
    async def scenario(client):
        meta = (await client.get("/.well-known/oauth-authorization-server")).json()
        assert meta["issuer"].rstrip("/") == MCP_ISSUER_URL
        assert meta["registration_endpoint"] == f"{MCP_ISSUER_URL}/register"
        assert "S256" in meta["code_challenge_methods_supported"]
        pr = (await client.get("/.well-known/oauth-protected-resource/mcp")).json()
        assert pr["resource"].rstrip("/") == MCP_RESOURCE_URL

    _run(store, scenario)


def test_mcp_without_a_token_says_where_to_sign_in(store, principal):
    async def scenario(client):
        r = await _initialize(client, None)
        assert r.status_code == 401
        assert "oauth-protected-resource/mcp" in r.headers.get("www-authenticate", "")

    _run(store, scenario)


# ── Registration and consent ───────────────────────────────────────────────────

def test_a_redirect_that_is_not_https_or_loopback_cannot_register(store, principal):
    async def scenario(client):
        r = await _register(client, "http://evil.example.com/cb")
        assert r.status_code == 400

    _run(store, scenario)


def test_consent_page_marks_known_clients_and_shows_where_the_code_goes(store, principal):
    async def scenario(client):
        client_id = (await _register(client)).json()["client_id"]
        request_id = await _authorize(client, client_id, _pkce()[1])
        d = oauth_provider.consent_details(request_id, store=store)
        assert d["client_name"] == "Claude" and d["verified"] is True
        assert d["redirect_hosts"] == ["claude.ai"]

    _run(store, scenario)


def test_a_consent_link_answers_once(store, principal):
    async def scenario(client):
        client_id = (await _register(client)).json()["client_id"]
        request_id = await _authorize(client, client_id, _pkce()[1])
        oauth_provider.complete_consent(request_id, user_id=USER, company_id=COMPANY, allow=True, store=store)
        with pytest.raises(oauth_provider.ConsentError):
            oauth_provider.complete_consent(request_id, user_id=USER, company_id=COMPANY, allow=True, store=store)

    _run(store, scenario)


def test_declining_sends_access_denied_back(store, principal):
    async def scenario(client):
        client_id = (await _register(client)).json()["client_id"]
        request_id = await _authorize(client, client_id, _pkce()[1])
        back = oauth_provider.complete_consent(request_id, user_id=USER, company_id=COMPANY,
                                               allow=False, store=store)
        q = parse_qs(urlparse(back).query)
        assert q["error"] == ["access_denied"] and "code" not in q

    _run(store, scenario)


# ── Tokens ─────────────────────────────────────────────────────────────────────

def test_nothing_secret_is_stored_in_the_clear(store, principal):
    async def scenario(client):
        _, tokens, code, _ = await _connect(client, store)
        dumped = repr(store._db.tables)
        for secret in (tokens["access_token"], tokens["refresh_token"], code):
            assert secret not in dumped

    _run(store, scenario)


def test_a_code_works_once(store, principal):
    async def scenario(client):
        client_id, _, code, verifier = await _connect(client, store)
        r = await client.post("/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
            "client_id": client_id, "code_verifier": verifier})
        assert r.status_code == 400 and r.json()["error"] == "invalid_grant"

    _run(store, scenario)


def test_a_wrong_pkce_verifier_gets_no_token(store, principal):
    async def scenario(client):
        client_id = (await _register(client)).json()["client_id"]
        _, challenge = _pkce()
        request_id = await _authorize(client, client_id, challenge)
        back = oauth_provider.complete_consent(request_id, user_id=USER, company_id=COMPANY, allow=True, store=store)
        code = parse_qs(urlparse(back).query)["code"][0]
        r = await client.post("/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
            "client_id": client_id, "code_verifier": "x" * 50})
        assert r.status_code == 400 and r.json()["error"] == "invalid_grant"

    _run(store, scenario)


def test_refresh_rotates_and_a_reused_refresh_token_kills_the_connection(store, principal):
    async def scenario(client):
        client_id, tokens, _, _ = await _connect(client, store)
        first = await client.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                                  "refresh_token": tokens["refresh_token"]})
        assert first.status_code == 200
        fresh = first.json()
        assert fresh["refresh_token"] != tokens["refresh_token"]
        assert (await _initialize(client, fresh["access_token"])).status_code == 200

        # The old refresh token again: only a stolen copy is ever used twice.
        replay = await client.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                                   "refresh_token": tokens["refresh_token"]})
        assert replay.status_code == 400
        assert (await _initialize(client, fresh["access_token"])).status_code == 401

    _run(store, scenario)


def test_revoking_disconnects(store, principal):
    async def scenario(client):
        client_id, tokens, _, _ = await _connect(client, store)
        # mcp 2.1.1 declares client_secret as `str | None` with no default, so even a
        # public client must send the field (empty). A client that omits it gets a 400 and
        # stays connected until it is disconnected from Agentra's own settings.
        r = await client.post("/revoke", data={"token": tokens["access_token"], "client_id": client_id,
                                               "client_secret": ""})
        assert r.status_code == 200
        assert (await _initialize(client, tokens["access_token"])).status_code == 401
        refresh = await client.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                                    "refresh_token": tokens["refresh_token"]})
        assert refresh.status_code == 400

    _run(store, scenario)


# ── Tools ──────────────────────────────────────────────────────────────────────

def test_a_connected_assistant_lists_tools_and_reads_approvals(store, principal):
    async def scenario(client):
        _, tokens, _, _ = await _connect(client, store)
        token = tokens["access_token"]
        assert (await _initialize(client, token)).status_code == 200

        listed = (await _rpc(client, token, "tools/list", rid=2)).json()["result"]["tools"]
        names = {t["name"] for t in listed}
        assert names == {"ask_alex", "check_alex_turn", "list_approvals", "list_tasks",
                         "get_task", "list_documents", "get_briefings", "get_team_activity",
                         "list_posts", "get_ai_visibility", "list_connections", "list_routines"}
        assert all(t["annotations"]["readOnlyHint"] for t in listed
                   if t["name"] not in ("ask_alex",))
        ask = next(t for t in listed if t["name"] == "ask_alex")
        assert "ctx" not in ask["inputSchema"]["properties"]
        assert ask["annotations"]["destructiveHint"] is True

        called = (await _rpc(client, token, "tools/call",
                             {"name": "list_approvals", "arguments": {}}, rid=3)).json()["result"]
        assert not called.get("isError"), called
        # A plain-dict result goes back as JSON text, which is what assistants read.
        data = json.loads(called["content"][0]["text"])
        assert data["approvals"][0]["id"] == "a1"
        assert data["waiting_on_you"]["pending_approvals"] == 2

    _run(store, scenario)


def test_what_a_role_cannot_see_is_refused_in_words(store, monkeypatch, principal):
    async def scenario(client):
        _, tokens, _, _ = await _connect(client, store)
        member = workspace.Principal(user_id=USER, company_id=COMPANY,
                                     rbac={"role": "member", "is_full_access": False, "department_ids": []})
        monkeypatch.setattr(workspace, "resolve", lambda u, c: member)
        called = (await _rpc(client, tokens["access_token"], "tools/call",
                             {"name": "list_connections", "arguments": {}})).json()["result"]
        assert called["isError"] is True
        assert "owner or an admin" in called["content"][0]["text"]

    _run(store, scenario)


def test_a_removed_member_is_refused_on_the_next_call(store, monkeypatch, principal):
    async def scenario(client):
        _, tokens, _, _ = await _connect(client, store)

        def gone(u, c):
            raise workspace.NotAMember("You are no longer a member of this Agentra workspace.")

        monkeypatch.setattr(workspace, "resolve", gone)
        called = (await _rpc(client, tokens["access_token"], "tools/call",
                             {"name": "list_approvals", "arguments": {}})).json()["result"]
        assert called["isError"] is True
        assert "no longer a member" in called["content"][0]["text"]

    _run(store, scenario)


# ── Department scope ───────────────────────────────────────────────────────────

def test_a_department_member_sees_only_their_department():
    p = workspace.Principal(user_id=USER, company_id=COMPANY,
                            rbac={"role": "member", "is_full_access": False, "department_ids": ["d-sales"]})
    assert p.sees_department("d-sales")
    assert not p.sees_department("d-marketing")
    # Company-wide work (no department) is the founder's, not a department member's.
    assert not p.sees_department(None)


def test_tasks_and_documents_are_filtered_by_department(monkeypatch):
    from app.core.container import container

    p = workspace.Principal(user_id=USER, company_id=COMPANY,
                            rbac={"role": "member", "is_full_access": False, "department_ids": ["d-sales"]})
    rows = [{"id": "t1", "department_id": "d-sales"}, {"id": "t2", "department_id": "d-marketing"},
            {"id": "t3", "department_id": None}]
    monkeypatch.setattr(type(container.task), "get_tasks", lambda self, c, s=None: rows, raising=False)
    monkeypatch.setattr(type(container.document), "list_documents",
                        lambda self, c, category=None: rows, raising=False)
    monkeypatch.setattr(workspace, "_department_names", lambda c: {})
    assert [t["id"] for t in workspace.tasks(p)] == ["t1"]
    assert [d["id"] for d in workspace.documents(p)] == ["t1"]


# ── A long Alex turn ───────────────────────────────────────────────────────────

def test_a_long_alex_turn_comes_back_working_then_done_and_only_to_its_owner(store, principal, monkeypatch):
    from app.core.container import container
    from app.mcp import alex_turns, server as mcp_server

    seen = {}

    async def fake_stream(self, *, company_id, company, user_message, session_id=None, requester=None, **_):
        seen.update(company_id=company_id, message=user_message, requester=requester)
        yield {"type": "session", "session_id": "sess-1"}
        yield {"type": "token", "content": "Elliot queued 3 emails "}
        await asyncio.sleep(0.6)            # longer than the tool waits
        yield {"type": "token", "content": "for your approval."}
        yield {"type": "done"}

    monkeypatch.setattr(type(container.chat), "send_message_stream", fake_stream, raising=False)
    monkeypatch.setattr(mcp_server, "WAIT_SECONDS", 0.2)
    monkeypatch.setattr(workspace, "documents", lambda _p, *a, **k: [])
    monkeypatch.setattr(alex_turns, "turns", alex_turns.AlexTurns())
    monkeypatch.setattr(mcp_server, "turns", alex_turns.turns)

    async def scenario(client):
        _, tokens, _, _ = await _connect(client, store)
        token = tokens["access_token"]
        first = json.loads((await _rpc(client, token, "tools/call", {
            "name": "ask_alex", "arguments": {"message": "Set up the welcome sequence"}})
        ).json()["result"]["content"][0]["text"])
        assert first["status"] == "working" and first["conversation_id"] == "sess-1"

        # Someone else in the same process cannot read it.
        other = workspace.Principal(user_id="someone-else", company_id=COMPANY, rbac={"role": "owner"})
        assert alex_turns.turns.get(first["turn_id"], other) is None

        await asyncio.sleep(0.7)
        done = json.loads((await _rpc(client, token, "tools/call", {
            "name": "check_alex_turn", "arguments": {"turn_id": first["turn_id"]}}, rid=2)
        ).json()["result"]["content"][0]["text"])
        assert done["status"] == "done"
        assert done["reply"] == "Elliot queued 3 emails for your approval."
        assert done["conversation_url"].endswith("/chat/sess-1")
        assert done["waiting_on_you"]["pending_approvals"] == 2

    _run(store, scenario)
    # The founder is addressed as the founder - no teammate scope for an owner.
    assert seen == {"company_id": COMPANY, "message": "Set up the welcome sequence", "requester": None}


def test_a_document_link_is_only_given_when_it_opens_without_agentra_sign_in(monkeypatch):
    from app.core.container import container

    p = workspace.Principal(user_id=USER, company_id=COMPANY, rbac={"role": "owner", "is_full_access": True})
    rows = [{"id": "d1", "file_url": "/api/v1/deliverables/r1/plan.xlsx"},
            {"id": "d2", "file_url": "https://docs.google.com/presentation/d/x"}]
    monkeypatch.setattr(type(container.document), "list_documents",
                        lambda self, c, category=None: rows, raising=False)
    monkeypatch.setattr(workspace, "_department_names", lambda c: {})
    by_id = {d["id"]: d for d in workspace.documents(p)}
    assert by_id["d1"]["url"] is None and by_id["d1"]["open_in_app"].endswith("/documents")
    assert by_id["d2"]["url"] == "https://docs.google.com/presentation/d/x"


def test_a_new_user_gets_ready_made_prompts(store, principal):
    async def scenario(client):
        _, tokens, _, _ = await _connect(client, store)
        token = tokens["access_token"]
        listed = (await _rpc(client, token, "prompts/list", rid=2)).json()["result"]["prompts"]
        names = {p["name"] for p in listed}
        assert {"approvals", "weekly_review", "what_can_my_team_do", "delegate",
                "plan_next_weeks_posts"} <= names
        got = (await _rpc(client, token, "prompts/get",
                          {"name": "delegate", "arguments": {"task": "write a launch email"}}, rid=3)).json()
        text = got["result"]["messages"][0]["content"]["text"]
        assert "write a launch email" in text

    _run(store, scenario)


# ── Hardening ──────────────────────────────────────────────────────────────────

def test_sign_in_endpoints_are_rate_limited_per_address(store, principal, monkeypatch):
    from app.mcp import rate_limit
    monkeypatch.setattr(rate_limit, "RULES", {"/register": (2, 600)})

    async def scenario(client):
        ok = [await _register(client) for _ in range(2)]
        assert all(r.status_code == 201 for r in ok)
        third = await _register(client)
        assert third.status_code == 429 and int(third.headers["retry-after"]) > 0
        # Another address is not held back by the first one's limit.
        other = await client.post("/register", headers={"X-Real-IP": "203.0.113.9"}, json={
            "redirect_uris": [REDIRECT], "client_name": "Claude", "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
        assert other.status_code == 201

    _run(store, scenario)


def test_purge_keeps_only_what_can_still_be_used(store):
    from datetime import datetime, timedelta, timezone
    old = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    recent = datetime.now(timezone.utc).isoformat()
    t = store._db.tables
    t["mcp_oauth_clients"] = [
        {"client_id": "used", "client_info": {}, "created_at": old},
        {"client_id": "never-used", "client_info": {}, "created_at": old},
        {"client_id": "just-registered", "client_info": {}, "created_at": recent},
    ]
    t["mcp_oauth_requests"] = [{"id": "r-old", "client_id": "used", "expires_at": old},
                               {"id": "r-live", "client_id": "used", "expires_at": "2999-01-01T00:00:00+00:00"}]
    t["mcp_oauth_codes"] = [{"code_hash": "c-old", "client_id": "used", "expires_at": old}]
    t["mcp_oauth_tokens"] = [
        {"token_hash": "live", "client_id": "used", "expires_at": "2999-01-01T00:00:00+00:00", "revoked_at": None},
        {"token_hash": "long-expired", "client_id": "used", "expires_at": old, "revoked_at": None},
        {"token_hash": "long-revoked", "client_id": "used", "expires_at": "2999-01-01T00:00:00+00:00", "revoked_at": old},
    ]
    out = store.purge_expired()
    assert [r["id"] for r in t["mcp_oauth_requests"]] == ["r-live"]
    assert t["mcp_oauth_codes"] == []
    assert [r["token_hash"] for r in t["mcp_oauth_tokens"]] == ["live"]
    assert sorted(r["client_id"] for r in t["mcp_oauth_clients"]) == ["just-registered", "used"]
    assert out == {"requests": 1, "codes": 1, "tokens": 2, "clients": 1}


def test_ask_alex_is_capped_per_hour(monkeypatch):
    from app.mcp import alex_turns

    async def scenario():
        reg = alex_turns.AlexTurns()
        monkeypatch.setattr(alex_turns, "MAX_STARTED_PER_HOUR", 2)
        p = workspace.Principal(user_id=USER, company_id=COMPANY, rbac={"role": "owner"})

        async def instant(self, turn, p, requester):
            turn.done.set()

        monkeypatch.setattr(alex_turns.AlexTurns, "_run", instant)
        reg.start(p, "one", None, None)
        reg.start(p, "two", None, None)
        with pytest.raises(alex_turns.TurnLimit):
            reg.start(p, "three", None, None)

    asyncio.run(scenario())
