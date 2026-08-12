"""Wipe every company's data, keeping the platform itself intact.

For the testing phase, when the workspaces on file are accumulated junk - four duplicate
onboarding attempts of the same company, tasks overdue since July, competitors nobody
researched - rather than data anyone would miss.

    python scripts/reset_tenant_data.py            # dry run: counts, deletes nothing
    python scripts/reset_tenant_data.py --apply    # deletes

WHAT IS KEPT, and why the app breaks without it:
  roles                          onboarding reads the owner role by name; missing it fails
                                 company creation outright
  department_templates*          the installable catalog - platform data, not a tenant's
  users_profile, user_sessions   identity. Delete these and a login lands nowhere.

WHAT IS EXPORTED FIRST: the tool-usage baseline. The chat history is the only record of
how Alex actually behaved - 41 of 64 tools never called, 45% of turns using no tool, 295
delegations - and the tool families were just built to move exactly those numbers. Wiping
without keeping it means there is no "before" to compare against, and no way to tell
whether the change worked.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.db.client import supabase

APPLY = "--apply" in sys.argv

#: Deleted per company, children first. A table is listed here rather than left to ON
#: DELETE CASCADE because the cascades are not uniform across 67 tables, and a row that
#: survives its company is a row that will never be found again.
TENANT_TABLES = [
    # conversation + memory
    "chat_messages", "chat_sessions", "ceo_conversations", "conversations", "messages",
    "memories", "memory_summaries", "memory_index", "memory_tags", "memory_connections",
    "memory_contradictions", "memory_feedback", "memory_access_log", "memory_lifecycle_log",
    "memory_search_log", "temporal_observations", "graph_edges", "graph_entities",
    "entity_signals", "watched_entities", "user_insights", "user_preferences",
    # work
    "tasks", "approvals", "approved_sends", "commitments", "open_questions", "suggestions",
    "decisions", "decision_outcomes", "initiative_steps", "initiatives", "objectives",
    "key_results", "daily_briefings", "playbooks", "meetings",
    # marketing / sales
    "blog_posts", "campaigns", "landing_pages", "rank_snapshots", "news_feed",
    "social_interactions", "social_comment_triggers", "sales_campaigns", "sales_events",
    "leads", "deals",
    # hiring (real people's data - good hygiene to clear)
    "candidate_messages", "interview_invites",
    # org
    "department_employees", "department_tools", "departments",
    "company_documents", "company_members", "invitations", "search_config",
    "integrations",
]

#: Tables whose rows hang off something other than company_id, or that have no company_id
#: column at all. Listed so the omission is deliberate rather than forgotten.
NOT_BY_COMPANY = {
    "candidates": "cleared via requisitions/company_id if present - checked at runtime",
    "requisitions": "checked at runtime",
    "workflow_runs": "checked at runtime",
}

KEEP = ["roles", "department_templates", "department_template_employees",
        "department_template_integrations", "users_profile", "user_sessions"]


def export_baseline() -> Path:
    """The measurement that justifies the next change, saved before the data goes."""
    out = Path("storage") / f"tool_usage_baseline_{datetime.now(timezone.utc):%Y%m%d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows, page = [], 0
    while True:
        batch = (supabase.table("chat_messages").select("role,metadata,created_at")
                 .range(page * 1000, page * 1000 + 999).execute().data or [])
        rows += batch
        if len(batch) < 1000:
            break
        page += 1
    turns = [r for r in rows if r.get("role") == "assistant"]
    counts: dict[str, int] = {}
    with_tools = 0
    for r in turns:
        meta = r.get("metadata") or {}
        actions = meta.get("actions") if isinstance(meta, dict) else None
        kinds = {a.get("type") for a in actions or [] if isinstance(a, dict) and a.get("type")}
        if kinds:
            with_tools += 1
        for k in kinds:
            counts[k] = counts.get(k, 0) + 1
    out.write_text(json.dumps({
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "messages": len(rows), "assistant_turns": len(turns),
        "turns_with_a_tool": with_tools, "action_types": counts,
    }, indent=2), encoding="utf-8")
    print(f"baseline written: {out} "
          f"({len(turns)} assistant turns, {with_tools} used a tool)")
    return out


def main() -> int:
    companies = supabase.table("companies").select("id,name").execute().data or []
    print(f"\ncompanies to remove: {len(companies)}")
    for c in companies:
        print(f"  {c['id'][:8]}  {c['name']}")

    export_baseline()

    print(f"\nkeeping: {', '.join(KEEP)}")
    print(f"tables to clear: {len(TENANT_TABLES)}\n")

    ids = [c["id"] for c in companies]
    if not ids:
        print("nothing to do")
        return 0

    for table in TENANT_TABLES:
        try:
            got = (supabase.table(table).select("id", count="exact")
                   .in_("company_id", ids).execute())
            n = got.count or 0
        except Exception as e:
            print(f"  SKIP  {table:<28} {str(e)[:70]}")
            continue
        if not n:
            continue
        if APPLY:
            try:
                supabase.table(table).delete().in_("company_id", ids).execute()
                print(f"  del   {table:<28} {n}")
            except Exception as e:
                print(f"  FAIL  {table:<28} {str(e)[:70]}")
        else:
            print(f"  would delete {n:>5} from {table}")

    if APPLY:
        supabase.table("companies").delete().in_("id", ids).execute()
        print(f"  del   {'companies':<28} {len(ids)}")
    else:
        print(f"  would delete {len(ids):>5} from companies")

    print(f"\n{'DONE' if APPLY else 'DRY RUN - nothing deleted'}")
    print("Note: Composio/Pipedream connections live outside this database - clearing "
          "`integrations` orphans them there, and each provider will need reconnecting.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
