"""Fill `from_name` on mail that was read before the column existed.

Same shape and the same reasoning as `backfill_reply_to.py`: the sync records the display
name going forward, and everything already on file was stored without it. Those rows are the
ones a person's card would be built from today, so without this every card from history
would be called by a routing address instead of by the sender's own name.

READS AND WRITES ONE COLUMN. It re-fetches with the read call the sync uses, matches on the
Gmail message id, and sets `from_name` where the row has none. It sends nothing, judges
nothing, and touches no other column - so it is safe to re-run, and a sender who declared no
display name simply stays null.

    python scripts/backfill_from_name.py [days]

`days` is how far back to re-read, default 30.
"""
from __future__ import annotations

import asyncio
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PAGE = 100


def main() -> None:
    from app.db.client import supabase
    from app.services.inbox.gmail_inbox_sync import display_name
    from app.services.integrations.integration_action_service import IntegrationActionService

    days = int(sys.argv[1]) if len(sys.argv) > 1 else 30

    states = (supabase.table("gmail_sync_state").select("*")
              .eq("enabled", True).execute().data or [])
    if not states:
        print("No mailbox is enabled for reading.")
        return

    service = IntegrationActionService()
    filled = looked = 0

    for state in states:
        company_id = state.get("company_id")
        account = state.get("account_ref") or ""
        rows = (supabase.table("inbound_emails")
                .select("id,message_id,original_from")
                .eq("company_id", company_id).eq("source", "inbox")
                .is_("from_name", "null").limit(2000).execute().data or [])
        by_id = {str(r.get("message_id")): r for r in rows if r.get("message_id")}
        if not by_id:
            print(f"{account or '(default)'}: nothing left to fill")
            continue

        print(f"{account or '(default)'}: {len(by_id)} row(s) without from_name")

        # Day-sized slices, for the reason spelled out in backfill_reply_to: a single broad
        # query returns at most PAGE messages and would silently cover only the newest days.
        for day in range(days):
            window = f"newer_than:{day + 1}d older_than:{day}d" if day else "newer_than:1d"
            try:
                res = asyncio.run(service.execute(
                    company_id, "gmail", "email.find",
                    {"query": f"{window} in:inbox", "max_results": PAGE},
                    account_ref=account or None))
            except Exception as e:
                print(f"  day -{day}: fetch failed: {e}")
                continue
            if not res.get("success"):
                print(f"  day -{day}: mailbox unavailable: {res.get('error')}")
                continue

            messages = ((res.get("data") or {}).get("messages") or [])
            if len(messages) >= PAGE:
                print(f"  day -{day}: hit the {PAGE}-message cap - some of that day was "
                      f"not read")
            for m in messages:
                row = by_id.get(str(m.get("messageId") or m.get("id") or ""))
                if not row:
                    continue
                looked += 1
                name = display_name(m.get("sender") or "")
                if not name:
                    continue
                supabase.table("inbound_emails").update(
                    {"from_name": name}).eq("id", row["id"]).execute()
                filled += 1
                print(f"  {row.get('original_from')} -> {name}")

    print(f"\n{looked} row(s) matched a message, {filled} had a display name to record.")
    print("Rows still null declared no name - their card falls back to the address.")


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    main()
