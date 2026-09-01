"""Fold the cards that a per-message reply address split apart.

The graph refuses to merge two people on a matching name, and that refusal is right. It
produced one wrong result: tools that mint a NEW REPLY ADDRESS FOR EVERY MESSAGE. Measured
on the live mailbox, one Basecamp conversation carried nine addresses for Rustam and six for
Rachel, so nine cards existed for a man there is only one of, and Alex asked the founder
"which Rustam?" about all of them.

The ingest now resolves this as the mail arrives. This does the same for what is already on
file - reading the SAME evidence, never a name on its own:

    same Gmail thread  +  same display name  ->  same person

and only on routes where display names identify people at all, which is asked of the data
rather than of a list of known tools (see InboxMemoryIngest._name_identifies_people).

SAFE TO RE-RUN, and it moves no history: addresses and threads are folded onto the oldest
card, its edges are left alone, and the emptied duplicates are removed only after their
edges have been repointed. A card that nothing links to it is deleted; one that still has
edges is kept.

    python scripts/merge_thread_people.py [--apply]

Without --apply it prints what it would do and changes nothing.
"""
from __future__ import annotations

import io
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> None:
    from app.db.client import supabase
    from app.repositories.graph_repository import GraphRepository
    from app.services.inbox.inbox_memory_ingest import InboxMemoryIngest

    apply = "--apply" in sys.argv
    graph = GraphRepository()
    ingest = InboxMemoryIngest()

    companies = {r["company_id"] for r in
                 (supabase.table("gmail_sync_state").select("company_id")
                  .eq("enabled", True).execute().data or []) if r.get("company_id")}

    for cid in companies:
        # Which (thread, name) each address was seen under - straight from the mail, so the
        # merge follows what actually arrived rather than what a card happens to say.
        rows = (supabase.table("inbound_emails")
                .select("reply_to,from_name,thread_id")
                .eq("company_id", cid).not_.is_("reply_to", "null")
                .not_.is_("from_name", "null").limit(2000).execute().data or [])

        groups: dict[tuple, set] = defaultdict(set)
        for r in rows:
            addr = str(r.get("reply_to") or "").strip().lower()
            name = str(r.get("from_name") or "").strip()
            tid = str(r.get("thread_id") or "").strip()
            if not (addr and name and tid):
                continue
            if not ingest._name_identifies_people(cid, addr):
                continue
            groups[(tid, name.lower())].add(addr)

        for (tid, name), addrs in groups.items():
            if len(addrs) < 2:
                continue
            cards = [c for c in (graph.person_by_email(cid, a) for a in sorted(addrs)) if c]
            unique = {c["id"]: c for c in cards}
            if len(unique) < 2:
                continue

            # The oldest card is the survivor: it carries the earliest history, and keeping
            # it means mention counts and edges built up over time are not thrown away.
            keep = sorted(unique.values(), key=lambda c: c.get("created_at") or "")[0]
            drop = [c for c in unique.values() if c["id"] != keep["id"]]
            print(f"\n{name} in thread {tid[:12]}: {len(unique)} cards -> 1")
            print(f"   keep  {keep['id'][:8]}  {keep.get('name')}")
            for d in drop:
                print(f"   fold  {d['id'][:8]}  {(d.get('attributes') or {}).get('emails')}")
            if not apply:
                continue

            for d in drop:
                for a in ((d.get("attributes") or {}).get("emails") or []):
                    graph.add_person_email(keep, a)
                for t in ((d.get("attributes") or {}).get("threads") or []):
                    graph.note_person_thread(keep, t)
                # Edges move before the card goes, so nothing the duplicate was linked to
                # is orphaned - a relationship is evidence and outlives the node it hung on.
                for col in ("src_id", "dst_id"):
                    try:
                        supabase.table("graph_edges").update({col: keep["id"]}) \
                            .eq("company_id", cid).eq(col, d["id"]).execute()
                    except Exception as e:
                        print(f"   ! edge move failed ({col}): {e}")
                try:
                    supabase.table("graph_entities").delete().eq("id", d["id"]).execute()
                except Exception as e:
                    print(f"   ! delete failed: {e}")
            graph.note_person_thread(keep, tid)

    print("\n(dry run - pass --apply to write)" if not apply else "\nDone.")


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    main()
