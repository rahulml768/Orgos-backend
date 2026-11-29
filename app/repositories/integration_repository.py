from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class IntegrationRepository(BaseRepository):
    """Connected providers, now several accounts deep per provider.

    A company has rahul@ and info@, a brand Instagram and a founder's one, a LinkedIn page
    and a person. `unique (company_id, provider)` said otherwise, and sixteen call sites
    were written against that answer.

    So the single-account reads did not change: `get_by_company_and_provider` still returns
    ONE row - the primary - and everything built on it keeps working. Choosing between
    accounts is a new question, asked only by the callers that have to (see `get_accounts`).
    """

    def __init__(self):
        super().__init__("integrations")

    def get_by_company(self, company_id: str) -> list:
        result = self._db.table(self._table).select("*").eq("company_id", company_id).execute()
        return result.data or []

    def get_by_company_and_provider(self, company_id: str, provider: str):
        """The account to use when the caller did not name one.

        Deliberately still one row. Primary first, then whatever exists - a company that
        connected before is_primary existed has it defaulted to true anyway, and one that
        somehow has neither should get an account rather than nothing.
        """
        return (self.find_one(company_id=company_id, provider=provider, is_primary=True)
                or self.find_one(company_id=company_id, provider=provider))

    def get_accounts(self, company_id: str, provider: str) -> list:
        """Every account connected for this provider, primary first.

        For the callers that must not guess: sending as the wrong address breaks a
        customer's thread, and publishing to the wrong Instagram is public and permanent.
        """
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("provider", provider)
                    .execute()).data or []
        except Exception as e:
            log.warning(f"integration accounts unreadable for {provider}: {e}")
            return []
        return sorted(rows, key=lambda r: not r.get("is_primary"))

    def get_account(self, company_id: str, provider: str, account_ref: str):
        """One named account. Returns None rather than falling back to the primary -
        a caller that named an account wanted THAT one, and quietly substituting another
        is the failure this whole change exists to prevent."""
        if not account_ref:
            return None
        return self.find_one(company_id=company_id, provider=provider,
                             account_ref=account_ref)

    def find_by_address(self, company_id: str, provider: str, address: str):
        """The account that can act as this address - the question inbound routing asks.

        Matched against `config.addresses`, NOT against account_ref, because an address is
        not an account: info@ and rahul@ are routinely the same Google account reached
        through send-as, and one account can act as several addresses. Keying on the
        address would give one connection two rows and no way to pick between them.

        Returns None when nothing claims the address, which is the honest answer - a reply
        sent from an address the customer never wrote to breaks their thread and reads as
        though a stranger answered.
        """
        wanted = (address or "").strip().lower()
        if not wanted:
            return None
        for row in self.get_accounts(company_id, provider):
            known = (row.get("config") or {}).get("addresses") or []
            if any(str(a).strip().lower() == wanted for a in known):
                return row
        return None

    def clear_primary(self, company_id: str, provider: str) -> None:
        """No account is the default - the step before a new one takes it (one-primary index)."""
        (self._db.table(self._table).update({"is_primary": False})
         .eq("company_id", company_id).eq("provider", provider).execute())

    def set_primary(self, company_id: str, provider: str, account_ref: str) -> bool:
        """Move the default. Cleared first, because the partial unique index permits
        exactly one primary and would reject the second write otherwise."""
        try:
            (self._db.table(self._table).update({"is_primary": False})
             .eq("company_id", company_id).eq("provider", provider).execute())
            (self._db.table(self._table).update({"is_primary": True})
             .eq("company_id", company_id).eq("provider", provider)
             .eq("account_ref", account_ref or "").execute())
            return True
        except Exception as e:
            log.warning(f"could not set primary {provider}/{account_ref}: {e}")
            return False

    def get_active(self, company_id: str) -> list:
        result = (
            self._db.table(self._table)
            .select("provider, status, connection_id")
            .eq("company_id", company_id)
            .eq("status", "connected")
            .execute()
        )
        return result.data or []

    def upsert(self, data: dict):
        # account_ref completes the key. Defaulted here as well as in the schema so a
        # caller that predates multi-account writes to the same row it always did, rather
        # than creating a second one beside it.
        data = {**data, "account_ref": data.get("account_ref") or ""}
        result = self._db.table(self._table).upsert(
            data, on_conflict="company_id,provider,account_ref"
        ).execute()
        return result.data[0] if result.data else None

    def disconnect(self, company_id: str, provider: str, account_ref: str | None = None):
        """Disconnect one account, or every account of a provider.

        Defaults to all, which is what the existing callers mean: "disconnect Gmail" from
        a settings screen that only ever showed one.
        """
        q = (self._db.table(self._table)
             .update({"status": "disconnected", "connection_id": None})
             .eq("company_id", company_id).eq("provider", provider))
        if account_ref is not None:
            q = q.eq("account_ref", account_ref)
        result = q.execute()
        return result.data[0] if result.data else None

    def delete_account(self, company_id: str, provider: str, account_ref: str) -> None:
        """Remove one account row outright.

        Only for a row that has been superseded - a connection saved under its id before
        anyone had signed in, once the same connection is on file under the address it
        turned out to be. Deleting rather than disconnecting because there is nothing to
        disconnect: it is the same live connection, filed under a better name.
        """
        try:
            (self._db.table(self._table).delete()
             .eq("company_id", company_id).eq("provider", provider)
             .eq("account_ref", account_ref or "").execute())
        except Exception as e:
            log.warning(f"could not remove the superseded {provider} row: {e}")

    def merge_config(self, company_id: str, provider: str, patch: dict,
                     *, account_ref: str | None = None) -> dict | None:
        """Merge into one account's config.

        `account_ref` names which. Without it this takes the primary, which was the only
        possible behaviour when a provider had one row - and is wrong the moment it has
        two: the send-as list of a second Gmail written onto the first one's row makes
        `find_by_address` hand out an account that cannot send as that address.
        """
        existing = (self.get_account(company_id, provider, account_ref)
                    if account_ref is not None
                    else self.get_by_company_and_provider(company_id, provider))
        if existing:
            base = dict(existing.get("config") or {})
            if "action_permissions" in patch:
                merged_permissions = {
                    **(base.get("action_permissions") or {}),
                    **patch["action_permissions"],
                }
                base = {**base, **patch, "action_permissions": merged_permissions}
            else:
                base = {**base, **patch}
            config = base
            status = existing.get("status") or "configured"
            connection_id = existing.get("connection_id")
        else:
            config = patch
            status = "configured"
            connection_id = None

        return self.upsert({
            "company_id": company_id,
            "provider": provider,
            # Config is merged onto the account it was read from, so a permission granted
            # on info@ is not written onto rahul@'s row. The caller's `account_ref` wins
            # when it named one, because it may be writing to an account that has no row
            # yet - a second Gmail whose send-as list is being recorded for the first time.
            "account_ref": (account_ref if account_ref is not None
                            else (existing or {}).get("account_ref") or ""),
            "status": status,
            "connection_id": connection_id,
            "config": config,
        })
