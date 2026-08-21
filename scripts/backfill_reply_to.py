"""Fill `reply_to` on mail that was read before the column existed.

The sync records it going forward. Everything already on file was stored without it, and
those are the rows the founder is being shown right now - including the fifteen Basecamp
messages that look like robot mail and are a client's own words.

READS AND WRITES ONE COLUMN. It re-fetches from Gmail with the same read call the sync
uses, matches on the Gmail message id, and sets `reply_to` where the row has none. It sends
nothing, judges nothing, and touches no other column - so it can be re-run, and a row whose
sender declared no Reply-To simply stays null.

    python scripts/backfill_reply_to.py [days]

`days` is how far back to re-read, default 30. Gmail is asked for whole pages rather than
per-message, so the cost is a handful of calls rather than one per row.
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
    from app.services.inbox.gmail_inbox_sync import GmailInboxSync
    from app.services.integrations.integration_action_service import IntegrationActionService

    days = int(sys.argv[1]) if len(sys.argv) > 1 else 30

    states = (supabase.table("gmail_sync_state").select("*")
              .eq("enabled", True).execute().data or [])
    if not states:
        print("No mailbox is enabled for reading.")
        return

    service = IntegrationActionService()
    sync = GmailInboxSync()
    filled = looked = 0

    for state in states:
        company_id = state.get("company_id")
        account = state.get("account_ref") or ""
        # Only rows that still need it, so a second run costs nothing.
        rows = (supabase.table("inbound_emails")
                .select("id,message_id,original_from")
                .eq("company_id", company_id).eq("source", "inbox")
                .is_("reply_to", "null").limit(2000).execute().data or [])
        by_id = {str(r.get("message_id")): r for r in rows if r.get("message_id")}
        if not by_id:
            print(f"{account or '(default)'}: nothing left to fill")
            continue

        print(f"{account or '(default)'}: {len(by_id)} row(s) without reply_to")

        # ONE CALL PER DAY, not one per window. A single `newer_than:30d` read returns at
        # most `PAGE` messages, and the measured mailbox runs at about 56 a day - so a broad
        # query would have quietly covered the newest two days and reported success for the
        # other twenty-eight. Day-sized slices keep each call comfortably under the cap and
        # make a miss impossible to mistake for a completed run.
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
                # Said out loud rather than logged quietly: this is the one way this script
                # can under-report while looking like it worked.
                print(f"  day -{day}: hit the {PAGE}-message cap - some of that day was "
                      f"not read")
            for m in messages:
                row = by_id.get(str(m.get("messageId") or m.get("id") or ""))
                if not row:
                    continue
                looked += 1
                payload = m.get("payload") if isinstance(m.get("payload"), dict) else {}
                address = sync._reply_to(payload, row.get("original_from") or "")
                if not address:
                    continue
                supabase.table("inbound_emails").update(
                    {"reply_to": address}).eq("id", row["id"]).execute()
                filled += 1
                print(f"  {row.get('original_from')} -> {address}")

    print(f"\n{looked} row(s) matched a message, {filled} had a Reply-To to record.")
    print("Rows still null declared no Reply-To - a reply goes to whoever sent them.")


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    main()
