"""Fill in the embeddings that were never written, so old memory becomes findable again.

WHY THESE ROWS HAVE NONE. Every store here writes its row whether or not the embedding
service answered:

    vec = embed_text(...)
    if vec is not None:
        record["embedding"] = vec

That is the right call at write time - losing the founder's data because a third party ran
out of credit would be far worse than losing its searchability. But it does not heal: when
the service comes back, yesterday's rows still have no vector, and NOTHING will ever give
them one. They stay in the table, they are still there to read by id or by date, and they
are permanently invisible to every search that works by meaning.

Measured on this workspace during a Gemini credit outage: 366 of 900 memories, 20 of 130
graph entities and 9 of 456 observations - most of them written over two days. Among them
were 42 `agent_workflow` rows, which is exactly the memory the planner reads to decide how
to do a job it has done before.

Each table is embedded on the SAME text its repository embeds at write time, so a
backfilled row ranks the way it would have if the service had been up. Anything else would
make old rows subtly unfindable in a different way.

    python scripts/backfill_embeddings.py             # count what is missing, change nothing
    python scripts/backfill_embeddings.py --go        # actually fill them in
    python scripts/backfill_embeddings.py --go --limit 50
"""
from __future__ import annotations

import io
import sys
import time

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

COMPANY_ID = "1a3ec55b-5064-4c76-9464-ce8670059736"


def _memory_text(r: dict) -> str:
    # memory_repository embeds `full_content`, which is already stored in `content`.
    return (r.get("content") or "").strip()


def _entity_text(r: dict) -> str:
    # graph_repository embeds "<type>: <name>".
    return f"{(r.get('type') or '').strip()}: {(r.get('name') or '').strip()}".strip(": ")


def _decision_text(r: dict) -> str:
    # decision_repository embeds summary | decision | rationale.
    parts = [r.get("summary"), r.get("decision"), r.get("rationale")]
    return " | ".join(p for p in parts if p)


def _observation_text(r: dict) -> str:
    # temporal_repository embeds "<subject>: <detail>".
    return f"{(r.get('subject') or '').strip()}: {(r.get('detail') or '').strip()}".strip(": ")


#: table -> (columns to read, how to build the text that gets embedded)
TABLES = {
    "memories": ("id,content", _memory_text),
    "graph_entities": ("id,type,name", _entity_text),
    "decisions": ("id,summary,decision,rationale", _decision_text),
    "temporal_observations": ("id,subject,detail", _observation_text),
}


def main() -> None:
    args = sys.argv[1:]
    go = "--go" in args
    limit = 100000
    if "--limit" in args:
        limit = int(args[args.index("--limit") + 1])

    from app.core.embedding_client import embed_text
    from app.db.client import supabase

    if go and embed_text("probe") is None:
        print("  The embedding service is not answering - nothing to do yet.\n"
              "  Top up the AI Studio project that owns GEMINI_API_KEY and run this again.")
        return

    total_done = 0
    for table, (cols, build) in TABLES.items():
        try:
            rows = (supabase.table(table).select(cols)
                    .eq("company_id", COMPANY_ID).is_("embedding", "null")
                    .limit(limit).execute()).data or []
        except Exception as e:
            print(f"  {table:24} could not be read: {str(e)[:70]}")
            continue
        if not rows:
            print(f"  {table:24} nothing missing")
            continue
        if not go:
            print(f"  {table:24} {len(rows)} row(s) without an embedding")
            continue

        done = skipped = failed = 0
        t0 = time.time()
        for r in rows:
            text = build(r)
            if not text or len(text) < 3:
                # Nothing to embed. Left alone rather than given a vector for an empty
                # string, which would match everything weakly and nothing usefully.
                skipped += 1
                continue
            vec = embed_text(text)
            if vec is None:
                failed += 1
                if failed >= 5:
                    print(f"  {table:24} stopping - the service stopped answering "
                          f"after {done} row(s)")
                    break
                continue
            try:
                supabase.table(table).update({"embedding": vec}).eq("id", r["id"]).execute()
                done += 1
            except Exception as e:
                failed += 1
                print(f"    {r['id']}: {str(e)[:70]}")
        total_done += done
        print(f"  {table:24} filled {done}, skipped {skipped} (nothing to embed), "
              f"failed {failed}  [{time.time() - t0:.0f}s]")

    if not go:
        print("\n  Nothing was changed. Re-run with --go to fill these in.")
    else:
        print(f"\n  {total_done} row(s) are searchable by meaning again.")


if __name__ == "__main__":
    main()
