"""Connecting a second Gmail without breaking the first.

The multi-account machinery has been here for a while and is complete: `account_ref` on the
row, `get_accounts`, `get_account`, `find_by_address`, `set_primary`, and a unique index on
(company_id, provider, account_ref). Nothing filled account_ref.

So every connection of a provider landed on the same row. A founder connecting a second
Gmail did not get a second account - they replaced the first one's `connection_id` while its
`config.addresses` stayed put, which is worse than either outcome on its own:
`find_by_address` went on answering with that row for an address the new connection cannot
send as, and the reply left from the wrong mailbox. That is the precise failure the whole
reply-identity step exists to prevent, arriving through a door nobody was watching.

The fix is one value, and it has to be asked for rather than assumed: the account's own
address, from the provider. Two things happen at this callback and they are indistinguishable
without it - a founder RECONNECTING the Gmail they already had, and a founder ADDING another.
Keyed on identity, the first updates its row and the second creates one.
"""

from __future__ import annotations

import pytest

from app.services.integrations.integration_service import IntegrationService


class _Repo:
    """The rows, as a dict keyed the way the real unique index keys them."""

    def __init__(self, rows=()):
        self.rows = {(r["provider"], r.get("account_ref") or ""): dict(r) for r in rows}

    def get_accounts(self, company_id, provider):
        return [r for (p, _), r in self.rows.items() if p == provider]

    def get_account(self, company_id, provider, account_ref):
        return self.rows.get((provider, account_ref or ""))

    def get_by_company_and_provider(self, company_id, provider):
        found = self.get_accounts(company_id, provider)
        return next((r for r in found if r.get("is_primary")), found[0] if found else None)

    def upsert(self, data):
        key = (data["provider"], data.get("account_ref") or "")
        merged = {"is_primary": True, **self.rows.get(key, {}), **data}     # the column default
        # The real partial unique index: one primary per (company, provider).
        if merged.get("is_primary") and any(
                k != key and k[0] == data["provider"] and r.get("is_primary")
                for k, r in self.rows.items()):
            raise RuntimeError('duplicate key value violates unique constraint '
                               '"integrations_one_primary_per_provider"')
        self.rows[key] = merged
        return self.rows[key]

    def clear_primary(self, company_id, provider):
        for (row_provider, _), row in self.rows.items():
            if row_provider == provider:
                row["is_primary"] = False

    def delete_account(self, company_id, provider, account_ref):
        return self.rows.pop((provider, account_ref or ""), None)

    def set_primary(self, company_id, provider, account_ref):
        for (row_provider, _), row in self.rows.items():
            if row_provider == provider:
                row["is_primary"] = row.get("account_ref") == account_ref
        return True


def _service(rows=(), *, identity="", raises=False):
    service = IntegrationService.__new__(IntegrationService)
    service._repo = _Repo(rows)

    def _identify(company_id, provider, account_id, backend):
        if raises:
            return IntegrationService._account_ref_for(
                service, company_id, provider, account_id, backend)
        return identity

    service._account_ref_for = _identify           # type: ignore[assignment]
    return service


GMAIL_A = {"provider": "gmail", "account_ref": "rahul@gmail.com",
           "connection_id": "ca_A", "is_primary": True, "status": "connected",
           "config": {"addresses": ["rahul@gmail.com"]}}


def test_a_second_gmail_becomes_a_second_account():
    """The whole point. Two rows, two connections, and the first one still works."""
    s = _service([GMAIL_A], identity="rahul@nucleoanalytics.com")
    s.save_integration("co-1", None, "gmail", "ca_B", backend="composio")

    accounts = s._repo.get_accounts("co-1", "gmail")
    assert len(accounts) == 2
    assert {a["connection_id"] for a in accounts} == {"ca_A", "ca_B"}


def test_the_first_accounts_addresses_are_left_alone():
    """The damaging half of the old behaviour. Overwriting the row would leave
    `config.addresses` naming an address the NEW connection cannot send as - and
    find_by_address would keep handing it out."""
    s = _service([GMAIL_A], identity="rahul@nucleoanalytics.com")
    s.save_integration("co-1", None, "gmail", "ca_B", backend="composio")

    first = s._repo.get_account("co-1", "gmail", "rahul@gmail.com")
    assert first["connection_id"] == "ca_A"
    assert first["config"]["addresses"] == ["rahul@gmail.com"]


def test_reconnecting_the_same_account_updates_it_rather_than_duplicating():
    """The other thing this callback means. Same address, same row - a founder fixing an
    expired grant must not end up with two of the same mailbox."""
    s = _service([GMAIL_A], identity="rahul@gmail.com")
    s.save_integration("co-1", None, "gmail", "ca_NEW", backend="composio")

    accounts = s._repo.get_accounts("co-1", "gmail")
    assert len(accounts) == 1
    assert accounts[0]["connection_id"] == "ca_NEW"


def test_a_second_account_is_written_as_not_default_explicitly():
    """The bug that made "Add another" look like a dead button.

    `is_primary` defaults to TRUE in the schema, so leaving it out of the record does not
    mean "not the default" - it means "the default", and the partial unique index
    permitting one primary per provider rejected the insert:

        duplicate key value violates unique constraint
        "integrations_one_primary_per_provider"

    That surfaced as a 500 on save, and in the browser as "Could not start that
    connection" - two layers below the button, so the button appeared to do nothing.
    Omission and False are not the same value here, and the test has to check the value.
    """
    s = _service([GMAIL_A], identity="rahul@nucleoanalytics.com")
    s.save_integration("co-1", None, "gmail", "ca_B", backend="composio")

    second = s._repo.get_account("co-1", "gmail", "rahul@nucleoanalytics.com")
    assert second["is_primary"] is False, "must be written, not left to the column default"


def test_reconnecting_the_default_does_not_demote_it():
    """The other side of always writing the value: a founder fixing an expired grant on
    their main mailbox must not find the default has quietly moved to the other one."""
    s = _service([GMAIL_A], identity="rahul@gmail.com")
    s.save_integration("co-1", None, "gmail", "ca_NEW", backend="composio")
    assert s._repo.get_account("co-1", "gmail", "rahul@gmail.com")["is_primary"] is True


def test_the_first_account_becomes_the_default_and_later_ones_do_not_take_it():
    """Moving the default is a decision. Making it silently would re-point every existing
    caller at a mailbox nobody chose."""
    s = _service(identity="rahul@gmail.com")
    s.save_integration("co-1", None, "gmail", "ca_A", backend="composio")
    assert s._repo.get_account("co-1", "gmail", "rahul@gmail.com")["is_primary"] is True

    s2 = _service([GMAIL_A], identity="rahul@nucleoanalytics.com")
    s2.save_integration("co-1", None, "gmail", "ca_B", backend="composio")
    second = s2._repo.get_account("co-1", "gmail", "rahul@nucleoanalytics.com")
    assert not second.get("is_primary")


def test_a_provider_that_cannot_be_asked_behaves_exactly_as_before(monkeypatch):
    """Only Gmail can be identified today. Changing the behaviour of thirty other providers
    on the strength of one is how a working integration breaks for reasons nobody connects
    to this change."""
    s = IntegrationService.__new__(IntegrationService)
    s._repo = _Repo()
    assert s._account_ref_for("co-1", "slack", "ca_X", "composio") == ""


def test_an_unidentifiable_gmail_never_overwrites_a_different_one(monkeypatch):
    """The dangerous fallback. If the identity call fails, "" would land on whatever row is
    already there - which is the original bug. An extra row is a mess; a silently replaced
    connection is a reply from the wrong mailbox."""
    import app.integrations.registry as registry_mod

    class _Broken:
        async def execute(self, *a, **k):
            raise RuntimeError("composio down")

    monkeypatch.setattr(registry_mod, "get", lambda name: _Broken())

    s = IntegrationService.__new__(IntegrationService)
    s._repo = _Repo([GMAIL_A])
    assert s._account_ref_for("co-1", "gmail", "ca_B", "composio") == "ca_B"


def test_an_unidentifiable_first_gmail_is_still_allowed(monkeypatch):
    """Nothing to overwrite, so nothing to protect - and refusing here would block a
    founder from connecting at all because a profile call blipped."""
    import app.integrations.registry as registry_mod

    class _Broken:
        async def execute(self, *a, **k):
            raise RuntimeError("composio down")

    monkeypatch.setattr(registry_mod, "get", lambda name: _Broken())

    s = IntegrationService.__new__(IntegrationService)
    s._repo = _Repo()
    assert s._account_ref_for("co-1", "gmail", "ca_A", "composio") == ""


def test_reconcile_identifies_a_legacy_empty_gmail_account(monkeypatch):
    """A green connection with an empty key cannot be selected for read or autosend."""
    row = {"provider": "gmail", "account_ref": "", "connection_id": "ca_A",
           "is_primary": True, "status": "connected", "config": {}}
    s = _service([row], identity="rahul@nucleoanalytics.com")
    monkeypatch.setattr("app.integrations.registry.backend_for", lambda _row: "composio")
    monkeypatch.setattr(
        "app.services.inbox.reply_identity_service.ReplyIdentityService.refresh_addresses",
        lambda *a, **k: None,
    )

    out = s.reconcile_accounts("co-1", "gmail")

    assert out["identified"] == 1
    assert s._repo.get_account(
        "co-1", "gmail", "rahul@nucleoanalytics.com")["is_primary"] is True
    assert s._repo.get_account("co-1", "gmail", "") is None


# ── The surface a screen showing two accounts needs ─────────────────────────────

def test_accounts_are_listed_by_the_address_a_founder_recognises():
    """"acc-2" tells nobody which mailbox they are about to disconnect."""
    s = _service([GMAIL_A, {"provider": "gmail", "account_ref": "rahul@nucleoanalytics.com",
                            "connection_id": "ca_B", "status": "connected",
                            "config": {"primary_address": "rahul@nucleoanalytics.com",
                                       "addresses": ["rahul@nucleoanalytics.com"]}}])
    listed = s.get_provider_accounts("co-1", "gmail")
    assert {a["label"] for a in listed} == {"rahul@gmail.com", "rahul@nucleoanalytics.com"}
    assert [a for a in listed if a["is_primary"]][0]["label"] == "rahul@gmail.com"


def test_the_connection_handle_never_reaches_a_browser():
    """It is a credential. A screen needs to know which account, not how to use it."""
    s = _service([GMAIL_A])
    assert "connection_id" not in s.get_provider_accounts("co-1", "gmail")[0]


def test_disconnecting_without_naming_an_account_still_means_all_of_them():
    """Every caller written before a provider could have two accounts says "disconnect
    Gmail" and means the provider. Changing that default would make old buttons do
    something new and smaller than they say."""
    import inspect

    from app.services.integrations.integration_service import IntegrationService

    src = inspect.getsource(IntegrationService.disconnect_integration)
    assert "account_ref: str | None = None" in src


import os as _os
import pytest as _pytest

# These read a file from the frontend repository. The backend's CI checks out the backend alone, so
# there is no sibling folder to read: they run on a machine that has both and skip where it is absent.
_needs_frontend = _pytest.mark.skipif(
    not _os.path.isdir("../Orgos-frontend/src") and not _os.path.isdir("../orgos-frontend/src"),
    reason="the frontend repository is not checked out next to this one")


@_needs_frontend
def test_the_screen_disconnects_one_account_by_name():
    """From a list showing two, the un-named call would take down a mailbox the founder
    never touched."""
    src = open("../Orgos-frontend/src/components/features/integrations/"
               "ProviderAccounts.tsx", encoding="utf-8").read()
    assert "disconnect(token, provider, account.account_ref)" in src


@_needs_frontend
def test_the_default_account_is_visible_on_screen():
    """It answers for everything that did not ask by name - including the replies Alex
    sends. A founder who cannot see which one it is cannot know where their mail goes
    from."""
    src = open("../Orgos-frontend/src/components/features/integrations/"
               "ProviderAccounts.tsx", encoding="utf-8").read()
    assert "is_primary" in src and "Default" in src
    assert "Make default" in src


# ── The send-as list has to follow the account it came from ─────────────────────

def test_the_send_as_list_is_written_to_the_account_it_was_read_from(monkeypatch):
    """Second Gmail, first Gmail's row. `find_by_address` would then answer with an account
    that cannot send as that address, which is the failure one layer down from the one this
    file is about."""
    from app.services.inbox.reply_identity_service import ReplyIdentityService

    monkeypatch.setattr(ReplyIdentityService, "_send_as_from_gmail", staticmethod(
        lambda company_id, account_ref=None: [("rahul@nucleoanalytics.com", True)]))
    written: dict = {}

    class _R:
        def get_account(self, company_id, provider, account_ref):
            return {"config": {}, "account_ref": account_ref}

        def get_by_company_and_provider(self, *a):
            return {"config": {"addresses": ["rahul@gmail.com"]}}

        def merge_config(self, company_id, provider, patch, *, account_ref=None):
            written.update({"patch": patch, "account_ref": account_ref})
            return {}

    import app.repositories.integration_repository as repo_mod
    monkeypatch.setattr(repo_mod, "IntegrationRepository", _R)

    ReplyIdentityService().refresh_addresses("co-1", account_ref="rahul@nucleoanalytics.com")
    assert written["account_ref"] == "rahul@nucleoanalytics.com"
    assert written["patch"]["addresses"] == ["rahul@nucleoanalytics.com"]
    assert written["patch"]["primary_address"] == "rahul@nucleoanalytics.com"



# ── disconnect one mailbox, connect another ──────────────────────────────────────
# Measured: the founder disconnected one mailbox to connect a different one. The new
# connection was still INITIALIZING, so it could not be identified; the dead row still held
# the one primary slot; the save failed on "integrations_one_primary_per_provider".

OLD_DISCONNECTED = {"provider": "gmail", "account_ref": "founder@otherfirm.example",
                    "connection_id": None, "is_primary": True, "status": "disconnected",
                    "config": {"addresses": ["founder@otherfirm.example"]}}


def test_a_new_gmail_after_a_disconnect_saves_and_becomes_the_default():
    s = _service([OLD_DISCONNECTED], identity="founder@ourco.example")
    s.save_integration("co-1", None, "gmail", "ca_NEW", backend="composio")
    new = s._repo.get_account("co-1", "gmail", "founder@ourco.example")
    old = s._repo.get_account("co-1", "gmail", "founder@otherfirm.example")
    assert new["status"] == "connected" and new["is_primary"] is True
    assert old["is_primary"] is False and old["config"]["addresses"] == ["founder@otherfirm.example"]


def test_an_unidentifiable_gmail_after_a_disconnect_is_its_own_row(monkeypatch):
    """Still INITIALIZING, so the profile call fails - it is filed under its connection id,
    never on the disconnected mailbox's row (whose addresses it cannot send as)."""
    import app.integrations.registry as registry_mod

    class _Initializing:
        async def execute(self, *a, **k):
            return {"success": False, "error": "Connected account is not in an ACTIVE state"}

    monkeypatch.setattr(registry_mod, "get", lambda name: _Initializing())
    s = IntegrationService.__new__(IntegrationService)
    s._repo = _Repo([OLD_DISCONNECTED])
    assert s._account_ref_for("co-1", "gmail", "ca_NEW", "composio") == "ca_NEW"
    s.save_integration("co-1", None, "gmail", "ca_NEW", backend="composio")      # no collision
    assert s._repo.get_account("co-1", "gmail", "ca_NEW")["is_primary"] is True


def test_a_live_default_is_still_never_taken_silently():
    s = _service([GMAIL_A], identity="founder@ourco.example")
    s.save_integration("co-1", None, "gmail", "ca_NEW", backend="composio")
    assert s._repo.get_account("co-1", "gmail", "rahul@gmail.com")["is_primary"] is True
    assert s._repo.get_account("co-1", "gmail", "founder@ourco.example")["is_primary"] is False
