"""Read the mail already on file into contact history, so warm paths have evidence.

WHY ANYTHING NEEDS BACKFILLING. `note_contact` was added today; the mail it counts has
been arriving for months. Without this, a person the founder has exchanged twenty messages
with reads as "no contact on file" - the card exists, which is the only reason we know
them at all, and the graph cannot say why. Every one of those relationships scores weak,
which is worse than not scoring them: it is a confident wrong answer.

The messages are already stored. This counts them.

IDEMPOTENT ON PURPOSE - it SETS totals rather than incrementing them, so a re-run after a
failure produces the same graph rather than doubling every relationship. That is the only
way a backfill is safe to operate.

WHAT IS COUNTED, AND WHAT IS NOT. The same two verdicts the ingest already uses, and for
the reason its own docstring gives: asking "is this real mail" a second way here would mean
two rules deciding it, and the day they drift is the day a client lands in the dropped
pile. `attention='drop'` is the judge's answer on bulk mail - 1361 of 1597 messages in this
workspace - and `is_correspondence=false` is the triage's answer on machine-written mail.
Counted without them, every vendor that ever sent a receipt becomes a warm path.

Sent mail counts as outbound, and carries neither verdict: nothing judges our own outbound
mail, so it is admitted on its source alone. Meetings are not here - the calendar pass
records those as it reads them, and re-deriving them would need the events, not the graph.

    python scripts/backfill_contact_history.py           # count, change nothing
    python scripts/backfill_contact_history.py --go
"""
from __future__ import annotations

import io
import sys
from collections import defaultdict

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")


def main() -> None:
    go = "--go" in sys.argv[1:]

    from app.db.client import supabase
    from app.repositories.graph_repository import GraphRepository

    graph = GraphRepository()

    companies = {str(r["company_id"]) for r in
                 (supabase.table("gmail_sync_state").select("company_id")
                  .execute().data or []) if r.get("company_id")}
    if not companies:
        print("  no mailboxes on file - nothing to read")
        return

    for company_id in sorted(companies):
        rows: list[dict] = []
        page = 1000
        while True:
            got = (supabase.table("inbound_emails")
                   .select("source,original_from,original_to,reply_to,received_at,"
                           "attention,is_correspondence")
                   .eq("company_id", company_id).order("id")
                   .range(len(rows), len(rows) + page - 1).execute().data or [])
            rows += got
            if len(got) < page:
                break

        # address -> channel -> [count, earliest, latest]
        tally: dict = defaultdict(lambda: defaultdict(lambda: [0, None, None]))
        for r in rows:
            sent = (r.get("source") or "") == "sent"
            if not sent:
                # Both verdicts, exactly as the ingest applies them - see the module
                # docstring. Dropped is the judge on bulk mail, is_correspondence=false is
                # the triage on machine-written mail; either one means this is not a
                # person we know.
                if (r.get("attention") or "") == "drop":
                    continue
                if r.get("is_correspondence") is False:
                    continue
            # The same choice the live path makes: Reply-To names the human where a tool
            # did the sending, and the To header is who we actually wrote to.
            addr = ((r.get("original_to") if sent
                     else (r.get("reply_to") or r.get("original_from"))) or "").strip().lower()
            if not addr:
                continue
            slot = tally[addr]["outbound" if sent else "inbound"]
            when = r.get("received_at")
            slot[0] += 1
            if when:
                slot[1] = min(slot[1] or when, when)
                slot[2] = max(slot[2] or when, when)

        if not go:
            print(f"  {company_id[:8]}  {len(rows)} message(s) on file -> "
                  f"{len(tally)} address(es) with contact history")
            continue

        written = missing = cleared = 0
        wanted: set[str] = set()
        for addr, channels in tally.items():
            card = graph.person_by_email(company_id, addr)
            if not card:
                # No card means the message was never ingested into the graph - a gap in
                # the ingest, not something to paper over by inventing a person here.
                missing += 1
                continue
            wanted.add(str(card["id"]))
            for channel, (count, first_at, last_at) in channels.items():
                if graph.set_contact(card, channel, count, first_at, last_at):
                    written += 1

        # AUTHORITATIVE, NOT ADDITIVE. This pass has just read every message on file, so
        # any mail history on a card it did NOT reach is history no message supports any
        # more - a bulk sender that used to be counted before the verdicts were applied,
        # or an address whose mail has since been reclassified. Setting the right totals
        # and leaving the wrong ones behind would be the worst of both, so the ones with
        # no messages behind them are cleared.
        #
        # `meeting` is never touched: it comes from the calendar, which this has not read,
        # and clearing what you cannot rebuild is how a backfill destroys data.
        try:
            cards = (supabase.table("graph_entities").select("id,attributes")
                     .eq("company_id", company_id).eq("type", "person")
                     .limit(5000).execute().data or [])
        except Exception as e:
            print(f"  {company_id[:8]}  could not check for stale history: {str(e)[:60]}")
            cards = []
        for c in cards:
            if str(c["id"]) in wanted:
                continue
            attrs = dict(c.get("attributes") or {})
            if not any(k in attrs for k in ("inbound", "outbound")):
                continue
            for k in ("inbound", "outbound"):
                attrs.pop(k, None)
            try:
                supabase.table("graph_entities").update(
                    {"attributes": attrs}).eq("id", c["id"]).execute()
                cleared += 1
            except Exception as e:
                print(f"    {c['id']}: {str(e)[:60]}")

        print(f"  {company_id[:8]}  {written} channel total(s) written, "
              f"{cleared} stale cleared, {missing} address(es) with no card")

    if not go:
        print("\n  Nothing was changed. Re-run with --go.")


if __name__ == "__main__":
    main()
