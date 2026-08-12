"""A company has more than one of most things - and the sixteen callers that assume it has one must keep working.

`unique (company_id, provider)` said a company has one Gmail, one Instagram, one LinkedIn.
The smallest company has rahul@ and info@. The constraint did not just limit a feature, it
made the question unaskable - so the fix has to add the question without changing the
answer anything already relies on.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.repositories.integration_repository import IntegrationRepository


def _repo(rows: list | None = None) -> IntegrationRepository:
    repo = IntegrationRepository.__new__(IntegrationRepository)
    repo._table = "integrations"
    repo._db = MagicMock()
    repo._db.table.return_value.select.return_value.eq.return_value.eq.return_value \
        .execute.return_value = MagicMock(data=rows or [])
    return repo


GMAIL = [
    {"provider": "gmail", "account_ref": "info@nucleo.com", "is_primary": False},
    {"provider": "gmail", "account_ref": "rahul@nucleo.com", "is_primary": True},
]


# ── the answer the old callers depend on ─────────────────────────────────────

def test_the_single_account_read_still_returns_exactly_one_row():
    """Sixteen call sites treat this as "the Gmail". They must not start getting a list."""
    repo = _repo()
    with patch.object(IntegrationRepository, "find_one",
                      return_value=GMAIL[1]) as find_one:
        got = repo.get_by_company_and_provider("c1", "gmail")
    assert got == GMAIL[1]
    assert find_one.call_args.kwargs["is_primary"] is True


def test_a_connection_made_before_multi_account_is_still_found():
    """Its row has is_primary defaulted true, but a company that somehow has neither
    should get an account rather than nothing."""
    repo = _repo()
    with patch.object(IntegrationRepository, "find_one",
                      side_effect=[None, {"provider": "gmail", "account_ref": ""}]):
        assert repo.get_by_company_and_provider("c1", "gmail")["account_ref"] == ""


def test_an_old_upsert_writes_the_same_row_it_always_did():
    """Without the default it would create a second row beside the first, and the company
    would appear to have two Gmails after connecting one."""
    repo = _repo()
    repo._db.table.return_value.upsert.return_value.execute.return_value = MagicMock(
        data=[{"id": "x"}])
    repo.upsert({"company_id": "c1", "provider": "gmail", "status": "connected"})
    written = repo._db.table.return_value.upsert.call_args[0][0]
    assert written["account_ref"] == ""
    assert repo._db.table.return_value.upsert.call_args.kwargs["on_conflict"] == \
        "company_id,provider,account_ref"


# ── the new question ─────────────────────────────────────────────────────────

def test_every_account_comes_back_primary_first():
    repo = _repo(GMAIL)
    accounts = repo.get_accounts("c1", "gmail")
    assert [a["account_ref"] for a in accounts] == ["rahul@nucleo.com", "info@nucleo.com"]


def test_a_named_account_is_never_quietly_swapped_for_the_primary():
    """A caller that named info@ wanted info@. Falling back to rahul@ would send a
    customer's reply from an address they never wrote to - the exact failure this exists
    to prevent."""
    repo = _repo()
    with patch.object(IntegrationRepository, "find_one", return_value=None) as find_one:
        assert repo.get_account("c1", "gmail", "info@nucleo.com") is None
        assert find_one.call_args.kwargs["account_ref"] == "info@nucleo.com"


def test_asking_for_no_account_is_not_a_request_for_any_account():
    assert _repo().get_account("c1", "gmail", "") is None


def test_moving_the_default_clears_the_old_one_first():
    """The partial unique index permits one primary per provider - writing the new one
    without clearing the old is rejected by the database."""
    repo = _repo()
    assert repo.set_primary("c1", "gmail", "info@nucleo.com") is True
    updates = [c.kwargs.get("json") or c.args[0]
               for c in repo._db.table.return_value.update.call_args_list]
    assert updates[0] == {"is_primary": False}
    assert updates[1] == {"is_primary": True}


def test_an_address_is_matched_against_what_an_account_can_act_as():
    """info@ and rahul@ are one Google account reached through send-as. Keying on the
    address would have made two rows for one connection; routing has to ask which account
    can act as the address instead."""
    rows = [{"provider": "gmail", "account_ref": "google-sub-1", "is_primary": True,
             "config": {"addresses": ["rahul@nucleo.com", "info@nucleo.com"]}}]
    repo = _repo(rows)
    assert repo.find_by_address("c1", "gmail", "INFO@nucleo.com")["account_ref"] == "google-sub-1"


def test_an_unclaimed_address_returns_nothing_rather_than_the_primary():
    """Replying from an address the customer never wrote to breaks their thread and reads
    as though a stranger answered - better to ask."""
    rows = [{"provider": "gmail", "account_ref": "google-sub-1", "is_primary": True,
             "config": {"addresses": ["rahul@nucleo.com"]}}]
    assert _repo(rows).find_by_address("c1", "gmail", "sahil@nucleo.com") is None
    assert _repo(rows).find_by_address("c1", "gmail", "") is None


def test_disconnect_still_means_the_whole_provider_by_default():
    """"Disconnect Gmail" from a settings screen that only ever showed one account means
    all of it - a partial disconnect nobody asked for leaves a live connection behind."""
    repo = _repo()
    repo.disconnect("c1", "gmail")
    chain = repo._db.table.return_value.update.return_value.eq.return_value.eq.return_value
    assert not chain.eq.called
