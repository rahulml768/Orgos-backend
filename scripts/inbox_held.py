"""What was quietened this week, and who decided it.

The one screen that makes the rest of this honest.

Every tier above `drop` is defended by the same argument: holding is safe because the
message is still there. That argument is only true if somebody can actually look - and if
nobody ever does, `hold` is `drop` with a slower delivery, the learning has no way of being
found wrong, and a filter that quietly stops showing a customer reports success the whole
time.

So this exists before the founder-facing version of it does, because the loop cannot be
trusted without it and a script is available today.

    python scripts/inbox_held.py [days]

WHAT TO LOOK FOR:
  1. Anything you would have wanted to see. That is a false hold, and it is the only
     failure of this system that costs something.
  2. A sender held by a rule you disagree with - the rule is named, and it can be undone.
  3. A reason that does not survive reading. "low priority" is a label, not a reason; if
     the reasons are not arguable, the tier that wrote them is not being honest.
"""
from __future__ import annotations

import io
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BY_LABEL = {
    "structural": "the sender said so",
    "learned": "a rule this workspace learned",
    "founder": "you asked for it",
    "model": "Alex read it",
}


def main() -> None:
    from app.db.client import supabase

    days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    rows = (supabase.table("inbound_emails")
            .select("subject,original_from,forwarded_by,attention,attention_reason,"
                    "attention_by,received_at")
            .eq("source", "inbox").gte("received_at", since)
            .order("received_at", desc=True).limit(1000).execute().data or [])
    if not rows:
        print("Nothing read from a mailbox in that window.")
        return

    counts = Counter(r.get("attention") or "not looked at" for r in rows)
    print(f"{len(rows)} message(s) in the last {days} day(s)\n")
    for name in ("surface", "hold", "review", "drop", "not looked at"):
        if counts.get(name):
            print(f"  {name:14} {counts[name]:5}")

    surfaced = [r for r in rows if r.get("attention") == "surface"]
    held = [r for r in rows if r.get("attention") == "hold"]

    if surfaced:
        print(f"\n{'=' * 74}\nSURFACED - what you were shown\n{'=' * 74}")
        for r in surfaced[:40]:
            print(f"  {str(r.get('original_from'))[:30]:32} {str(r.get('subject'))[:40]:42}")
            print(f"      {BY_LABEL.get(r.get('attention_by'), '?')}: {r.get('attention_reason')}")

    if held:
        print(f"\n{'=' * 74}\nHELD - still here, not shown. THIS is the list to check\n{'=' * 74}")
        by_sender: dict[str, list[dict]] = {}
        for r in held:
            by_sender.setdefault(r.get("original_from") or "?", []).append(r)
        # Grouped by sender, because a wrong rule shows up as a whole sender being wrong -
        # and one sender is one decision to undo rather than forty messages to read.
        for sender, msgs in sorted(by_sender.items(), key=lambda kv: -len(kv[1])):
            who = BY_LABEL.get(msgs[0].get("attention_by"), "?")
            print(f"\n  {sender}  ({len(msgs)}) - {who}")
            reasons = {str(r.get("attention_reason") or "") for r in msgs}
            if len(reasons) == 1:
                print(f"    reason: {msgs[0].get('attention_reason')}")
                for r in msgs[:4]:
                    print(f"      · {str(r.get('subject'))[:60]}")
            else:
                # One reason per message when they differ. Printing the first one for the
                # whole group is how a sender that sends BOTH kinds - a project tool
                # carrying status noise and a client's actual words - gets summarised by
                # whichever happened to be newest, and the client's message disappears
                # behind "daily activity digest". The list exists to catch exactly that.
                for r in msgs[:6]:
                    print(f"      · {str(r.get('subject'))[:52]}")
                    print(f"          {r.get('attention_reason')}")
            if len(msgs) > (4 if len(reasons) == 1 else 6):
                print(f"      · …and {len(msgs) - (4 if len(reasons) == 1 else 6)} more")

    dropped = counts.get("drop", 0)
    print(f"\n{dropped} message(s) were dropped outright - bulk by two independent signals,")
    print("or sent by this workspace itself. Nothing learned can reach that verdict.")
    print("\nIf anything above should have been shown to you, that is the failure worth")
    print("fixing - and the rule behind it is named, so it can be undone by sender.")


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    main()
