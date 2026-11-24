"""Persistence for the MCP OAuth server: clients, pending consents, codes and tokens.

Synchronous on purpose, like every repository here; the async provider calls it through
`asyncio.to_thread`. Holds no OAuth rules - which grant is valid, when a code expires,
what a reused refresh token means - those live in `oauth_provider`. This file only knows
how the rows look and how to read and change them atomically.

Secrets never touch the database in the clear: a code or token is stored as its SHA-256,
so reading these tables yields nothing that can be presented to the server.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

CLIENTS = "mcp_oauth_clients"
REQUESTS = "mcp_oauth_requests"
CODES = "mcp_oauth_codes"
TOKENS = "mcp_oauth_tokens"


def new_secret() -> str:
    """256 bits from the OS. RFC 6749 asks for at least 128 for a code."""
    return secrets.token_urlsafe(32)


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def parse_ts(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


class OAuthStore:
    def __init__(self, db=None):
        self._db = db or supabase

    # ── Clients ────────────────────────────────────────────────────────────────

    def get_client(self, client_id: str) -> dict | None:
        rows = self._db.table(CLIENTS).select("client_info").eq("client_id", client_id).limit(1).execute().data
        return rows[0]["client_info"] if rows else None

    def save_client(self, client_id: str, client_info: dict) -> None:
        self._db.table(CLIENTS).upsert({"client_id": client_id, "client_info": client_info},
                                       on_conflict="client_id").execute()

    # ── Pending consent requests ───────────────────────────────────────────────

    def create_request(self, client_id: str, params: dict, ttl: timedelta) -> str:
        request_id = new_secret()
        self._db.table(REQUESTS).insert({
            "id": request_id, "client_id": client_id, "params": params,
            "expires_at": _iso(_now() + ttl),
        }).execute()
        return request_id

    def get_request(self, request_id: str) -> dict | None:
        """The request while it is still live. An expired one reads as absent."""
        rows = (self._db.table(REQUESTS).select("*").eq("id", request_id)
                .gt("expires_at", _iso(_now())).limit(1).execute().data)
        return rows[0] if rows else None

    def take_request(self, request_id: str) -> dict | None:
        """Delete the request and return it - once. A second consent on the same link, or
        two tabs submitting together, gets None: the delete is the lock."""
        rows = self._db.table(REQUESTS).delete().eq("id", request_id).execute().data or []
        if not rows:
            return None
        row = rows[0]
        expires = parse_ts(row.get("expires_at"))
        return row if expires and expires > _now() else None

    # ── Authorization codes ────────────────────────────────────────────────────

    def create_code(self, *, client_id: str, user_id: str, company_id: str, scopes: list[str],
                    code_challenge: str, redirect_uri: str, redirect_uri_provided_explicitly: bool,
                    resource: str | None, ttl: timedelta) -> str:
        code = new_secret()
        self._db.table(CODES).insert({
            "code_hash": digest(code), "client_id": client_id, "user_id": user_id,
            "company_id": company_id, "scopes": scopes, "code_challenge": code_challenge,
            "redirect_uri": redirect_uri,
            "redirect_uri_provided_explicitly": redirect_uri_provided_explicitly,
            "resource": resource, "expires_at": _iso(_now() + ttl),
        }).execute()
        return code

    def get_code(self, code: str) -> dict | None:
        rows = self._db.table(CODES).select("*").eq("code_hash", digest(code)).limit(1).execute().data
        return rows[0] if rows else None

    def take_code(self, code: str) -> dict | None:
        """Single use, enforced by the delete: only one exchange can get the row back."""
        rows = self._db.table(CODES).delete().eq("code_hash", digest(code)).execute().data or []
        return rows[0] if rows else None

    # ── Tokens ─────────────────────────────────────────────────────────────────

    def create_token(self, *, kind: str, family_id: str, client_id: str, user_id: str,
                     company_id: str, scopes: list[str], resource: str | None,
                     ttl: timedelta | None) -> tuple[str, datetime | None]:
        token = new_secret()
        expires = _now() + ttl if ttl else None
        self._db.table(TOKENS).insert({
            "token_hash": digest(token), "kind": kind, "family_id": family_id,
            "client_id": client_id, "user_id": user_id, "company_id": company_id,
            "scopes": scopes, "resource": resource,
            "expires_at": _iso(expires) if expires else None,
        }).execute()
        return token, expires

    def get_token(self, token: str, kind: str) -> dict | None:
        """The row whatever its state - revoked and expired included. Callers decide what
        a revoked row means; for a refresh token it means theft."""
        rows = (self._db.table(TOKENS).select("*").eq("token_hash", digest(token))
                .eq("kind", kind).limit(1).execute().data)
        return rows[0] if rows else None

    def revoke_if_live(self, token: str, kind: str) -> dict | None:
        """Mark one live token revoked and return it, or None when it was already revoked.
        Refresh rotation goes through here so that two refreshes racing with the same token
        cannot both succeed."""
        rows = (self._db.table(TOKENS).update({"revoked_at": _iso(_now())})
                .eq("token_hash", digest(token)).eq("kind", kind).is_("revoked_at", "null")
                .execute().data or [])
        return rows[0] if rows else None

    def revoke_family(self, family_id: str) -> None:
        (self._db.table(TOKENS).update({"revoked_at": _iso(_now())})
         .eq("family_id", family_id).is_("revoked_at", "null").execute())

    def revoke_for_user(self, user_id: str, company_id: str) -> int:
        """Every live token a person holds for one workspace - for 'disconnect' and for
        removing someone from the company."""
        rows = (self._db.table(TOKENS).update({"revoked_at": _iso(_now())})
                .eq("user_id", user_id).eq("company_id", company_id)
                .is_("revoked_at", "null").execute().data or [])
        return len(rows)

    def revoke_family_for_user(self, family_id: str, user_id: str, company_id: str) -> int:
        """One connection, and only if it is this person's - an id from someone else's
        list revokes nothing."""
        rows = (self._db.table(TOKENS).update({"revoked_at": _iso(_now())})
                .eq("family_id", family_id).eq("user_id", user_id).eq("company_id", company_id)
                .is_("revoked_at", "null").execute().data or [])
        return len(rows)

    def list_connections(self, user_id: str, company_id: str) -> list[dict]:
        """Live refresh tokens - one per connected app - with the client's name."""
        rows = (self._db.table(TOKENS).select("family_id, client_id, created_at, expires_at")
                .eq("user_id", user_id).eq("company_id", company_id).eq("kind", "refresh")
                .is_("revoked_at", "null").execute().data or [])
        now = _now()
        return [r for r in rows if (parse_ts(r.get("expires_at")) or now + timedelta(1)) > now]

    # ── Housekeeping ───────────────────────────────────────────────────────────

    def purge_expired(self) -> None:
        """Expired requests and codes are dead weight; tokens are kept for the audit trail."""
        now = _iso(_now())
        for table in (REQUESTS, CODES):
            try:
                self._db.table(table).delete().lt("expires_at", now).execute()
            except Exception as e:  # noqa: BLE001 - housekeeping never fails a request
                log.warning(f"mcp oauth purge of {table} failed: {e}")
