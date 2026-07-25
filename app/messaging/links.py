"""
Workspace → company resolution for inbound messaging.

A chat workspace (Slack team, Teams tenant) has to map to a Zavorik AI company before we can
act on its messages. This keeps that mapping in one place so adapters and the gateway
never hardcode it.

Storage is deliberately simple and migration-free: the link lives in the company's
`integrations` row metadata for the platform. Resolution order:
  1. An explicit stored link for (platform, workspace_id).
  2. If exactly one company has that platform connected, use it (single-workspace case).
  3. Otherwise None - never guess between several companies.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)


def link_workspace(company_id: str, platform: str, workspace_id: str) -> bool:
    """Remember that this platform workspace belongs to this company."""
    if not (company_id and platform and workspace_id):
        return False
    try:
        from app.db.client import supabase
        supabase.table("integrations").update(
            {"external_workspace_id": workspace_id}
        ).eq("company_id", company_id).eq("provider", platform).execute()
        return True
    except Exception as e:
        log.warning(f"link_workspace failed: {e}")
        return False


def resolve_company_id(platform: str, workspace_id: str) -> str | None:
    from app.db.client import supabase

    # 1. Explicit link.
    if workspace_id:
        try:
            rows = (supabase.table("integrations")
                    .select("company_id")
                    .eq("provider", platform)
                    .eq("external_workspace_id", workspace_id)
                    .limit(1).execute().data or [])
            if rows:
                return rows[0]["company_id"]
        except Exception as e:
            # Column may not exist yet - fall through to the single-connected case.
            log.debug(f"resolve_company_id link lookup skipped: {e}")

    # 2. Exactly one company with this platform connected → unambiguous.
    try:
        rows = (supabase.table("integrations")
                .select("company_id")
                .eq("provider", platform)
                .eq("status", "connected")
                .execute().data or [])
        company_ids = list({r["company_id"] for r in rows if r.get("company_id")})
        if len(company_ids) == 1:
            return company_ids[0]
        if len(company_ids) > 1:
            log.warning(f"messaging: {len(company_ids)} companies have {platform} "
                        f"connected but no workspace link for {workspace_id!r}")
    except Exception as e:
        log.warning(f"resolve_company_id fallback failed: {e}")
    return None
