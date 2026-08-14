"""What a real inbox actually looks like, before anyone designs a filter for it.

The whole forwarding pipeline rests on one assumption: a human chose to forward this, so it
matters. An inbox has no such fact, and the next step - deciding what deserves a founder's
attention - is the part that decides whether this feature is useful or a machine for missing
things.

That decision needs numbers, and nobody has them. How many arrive a day? What fraction is
machine-sent? How many are one person writing to one person? Guess wrong on the cheap tiers
and the model cost is per-message-per-day forever; guess wrong on what to drop and the miss
is silent, because a customer email nobody was shown looks exactly like a quiet week.

So `GmailInboxSync` collects and this reads. Nothing here judges - it counts what can be
counted for free, which is also the shortlist of signals a tier-0 filter would use. If those
signals account for most of the volume, the filter is cheap and the design is easy. If they
do not, that is worth knowing before writing the prompt rather than after.

    python scripts/inbox_report.py [company_id]
"""
from __future__ import annotations

import io
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: Gmail's own tabs. It has already sorted a large part of this and the answer is free -
#: any filter that ignores it is paying a model to re-derive what is already on the row.
_CATEGORIES = {
    "CATEGORY_PROMOTIONS": "promotions",
    "CATEGORY_SOCIAL": "social",
    "CATEGORY_UPDATES": "updates",
    "CATEGORY_FORUMS": "forums",
    "SPAM": "spam",
}


def arrived_on(row: dict) -> str:
    """The day the message actually arrived, not the day we stored it.

    `received_at` is our write time, and a backfill writes a week of mail inside one
    second - which read as "47 messages a day" for a mailbox that gets about thirty. That
    number is the one the filter's cost is sized against, so getting it wrong by the width
    of a backfill sizes it against a day that never happened.

    Falls back to the write time, which is honest on the forward path: an email lands there
    within seconds of being sent.
    """
    stamp = str((row.get("raw") or {}).get("messageTimestamp") or "")
    return (stamp or str(row.get("received_at") or ""))[:10]


def in_primary(row: dict) -> bool:
    """Gmail left it in the Primary tab - it sorted nothing away."""
    ids = set(((row.get("raw") or {}).get("labelIds")) or [])
    return not (set(_CATEGORIES) & ids)


def bulk_headers(row: dict) -> bool:
    """The sender put a mass-mail header on it."""
    return bool(((row.get("raw") or {}).get("signals") or {}).get("bulk"))


def bar(n: int, total: int, width: int = 28) -> str:
    filled = 0 if not total else round(width * n / total)
    return "#" * filled + "." * (width - filled)


def main() -> None:
    from app.db.client import supabase

    query = (supabase.table("inbound_emails")
             .select("company_id,source,subject,original_from,original_to,raw,received_at")
             .eq("source", "inbox").order("received_at", desc=True).limit(2000))
    if len(sys.argv) > 1:
        query = query.eq("company_id", sys.argv[1])
    rows = query.execute().data or []

    if not rows:
        print("No inbox rows yet.\n"
              "Reading is off until a workspace agrees - see gmail_inbox_sync.enable_for().")
        return

    days = Counter(arrived_on(r) for r in rows)
    senders = Counter((r.get("original_from") or "?") for r in rows)
    labels: Counter = Counter()
    machine = 0

    for r in rows:
        ids = ((r.get("raw") or {}).get("labelIds")) or []
        hit = False
        for raw_label, name in _CATEGORIES.items():
            if raw_label in ids:
                labels[name] += 1
                hit = True
        if hit:
            machine += 1
        else:
            labels["primary"] += 1

    print(f"{len(rows)} message(s) on file, {len(days)} day(s) seen")
    if days:
        print(f"busiest day: {days.most_common(1)[0][1]} messages")
        print(f"average    : {len(rows) / max(len(days), 1):.0f} a day\n")

    print("WHAT GMAIL ALREADY SORTED  (free - no model call needed to know this)")
    for name, n in labels.most_common():
        print(f"  {name:11} {n:5}  {bar(n, len(rows))}  {100 * n / len(rows):.0f}%")

    print(f"\nMachine-sorted away: {machine}/{len(rows)} "
          f"({100 * machine / len(rows):.0f}%) - the cheap tier's likely reach")
    print(f"Left for the model : {len(rows) - machine} "
          f"({100 * (len(rows) - machine) / len(rows):.0f}%)")

    # The comparison the filter's design turns on. Gmail's tabs did well on one personal
    # inbox and cannot be built on: tabs are often off on the Workspace accounts this
    # feature is actually for, and then CATEGORY_* is simply absent. The bulk headers
    # travel with the message, so they read the same on any mailbox anywhere.
    with_bulk = sum(1 for r in rows if ((r.get("raw") or {}).get("signals") or {}).get("bulk"))
    have_signals = sum(1 for r in rows if (r.get("raw") or {}).get("signals") is not None)
    if have_signals:
        print(f"\nWHAT THE SENDER ADMITTED ABOUT ITSELF  ({have_signals} row(s) carry headers)")
        print(f"  bulk headers present {with_bulk:5}  {bar(with_bulk, have_signals)}"
              f"  {100 * with_bulk / have_signals:.0f}%")
        print(f"  none of them         {have_signals - with_bulk:5}  "
              f"{bar(have_signals - with_bulk, have_signals)}"
              f"  {100 * (have_signals - with_bulk) / have_signals:.0f}%")
        header_counts: Counter = Counter()
        for r in rows:
            for h in ((r.get("raw") or {}).get("signals") or {}).get("bulk") or []:
                header_counts[h] += 1
        for h, n in header_counts.most_common():
            print(f"     {h:26} {n}")
        agree = sum(1 for r in rows
                    if bulk_headers(r) and not in_primary(r))
        disagree = sum(1 for r in rows if bulk_headers(r) != (not in_primary(r)))
        print(f"\n  Both signals agree it is bulk : {agree:5}  "
              f"({100 * agree / len(rows):.0f}%)  <- the only safe place to drop")
        print(f"  They disagree                 : {disagree:5}  "
              f"({100 * disagree / len(rows):.0f}%)  <- send these to the model")
        print("\n  Do NOT drop on the headers alone. Measured here, the 8 they caught that\n"
              "  Gmail kept in Primary included a Render alert about this product's own\n"
              "  backend, a data-breach notice, and four login OTPs. Machine-sent is not\n"
              "  the same question as unwanted, and the gap between them is where a deploy\n"
              "  failure lives.")
    else:
        print("\n(no header signals recorded yet - rows predate them; re-run the backfill)")

    print("\nTOP SENDERS  (a repeat sender is a relationship, and free to check)")
    for addr, n in senders.most_common(12):
        print(f"  {n:4}  {addr}")

    once = sum(1 for _, n in senders.items() if n == 1)
    print(f"\n{once} sender(s) wrote exactly once, {len(senders)} distinct in total.")
    print("\nRead these before writing the filter prompt, not after: the cheap tiers only\n"
          "earn their place if they account for most of the volume.")


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    main()
