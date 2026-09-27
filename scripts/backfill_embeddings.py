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

AND THE OTHER JOB: --all, for when the PROVIDER changed.

A vector is only meaningful inside the model that produced it. Point EMBED_PROVIDER at a
different model and every stored vector becomes a coordinate in a space nothing queries
any more - not weaker, unrelated. So a provider switch is not "fill in the blanks", it is
re-embed everything, including the rows that already have a vector, across EVERY company:
similarity is scoped per company, so one workspace left behind is one workspace whose
memory silently returns strangers.

    python scripts/backfill_embeddings.py --all           # count every row, change nothing
    python scripts/backfill_embeddings.py --all --go      # re-embed all of them
"""
from __future__ import annotations

import io
import sys
import time

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")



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


def _fetch(table: str, cols: str, *, every: bool, limit: int) -> list[dict]:
    """Every matching row, paged.

    PostgREST answers at most a thousand rows per request whatever `limit` says, and a
    truncated read here is the worst possible failure: the run reports success, most rows
    are migrated, and the ones past the first page keep vectors from a model nothing
    queries any more. Half a migration is worse than none, so the pages are walked.

    ORDERED BY ID, AND IT IS NOT COSMETIC. An offset means nothing without a sort: rows
    come back in whatever order the scan produced, and that order shifts as rows are
    written - an UPDATE can move a tuple within the heap, and the running backend inserts
    while this reads. Unordered paging then skips rows and repeats others, and a skipped
    row is one that silently keeps a vector from the old model. Found the hard way while
    measuring this job's own progress by offset: the frontier appeared to move backwards.
    """
    from app.db.client import supabase

    rows: list[dict] = []
    page = 1000
    while len(rows) < limit:
        q = supabase.table(table).select(cols).order("id")
        if not every:
            # Every company, not one: this was pinned to a single workspace id, so after
            # the workspace was recreated it reported "nothing to do" while the new
            # company had no vectors at all. A missing vector is missing wherever it is.
            q = q.is_("embedding", "null")
        got = (q.range(len(rows), len(rows) + page - 1).execute()).data or []
        rows += got
        if len(got) < page:
            break
    return rows[:limit]


def main() -> None:
    args = sys.argv[1:]
    go = "--go" in args
    every = "--all" in args
    limit = 100000
    if "--limit" in args:
        limit = int(args[args.index("--limit") + 1])
    # WHY SO MANY WORKERS FOR SO LITTLE CPU. Measured mid-run at four: 0.9 rows/sec,
    # where the embedding calls alone sustain about eight. The time is not spent
    # embedding - it is spent in twenty separate Supabase round trips per batch, one
    # update per row. That is latency, not load, so it parallelises almost linearly and
    # the whole job goes from roughly seventy minutes to twenty.
    workers = 12
    if "--workers" in args:
        workers = max(1, int(args[args.index("--workers") + 1]))

    from concurrent.futures import ThreadPoolExecutor

    from app.core.embedding_client import EMBED_SPACE, embed_texts
    from app.db.client import supabase

    print(f"  embedding space: {EMBED_SPACE}")
    if every:
        print(f"  --all: re-embedding EVERY row of EVERY company, vector or not. "
              f"({workers} workers)")

    if go and not any(embed_texts(["probe"])):
        print("  The embedding service is not answering - nothing to do yet.\n"
              "  Check the key for EMBED_PROVIDER and run this again.")
        return

    total_done = total_failed = 0
    for table, (cols, build) in TABLES.items():
        try:
            rows = _fetch(table, cols, every=every, limit=limit)
        except Exception as e:
            print(f"  {table:24} could not be read: {str(e)[:70]}")
            continue
        if not rows:
            print(f"  {table:24} nothing to do")
            continue
        if not go:
            print(f"  {table:24} {len(rows)} row(s)")
            continue

        # Nothing to embed is not a failure and must not become an empty-string vector,
        # which would match everything weakly and nothing usefully.
        work = [(r["id"], build(r)) for r in rows]
        work = [(i, t) for i, t in work if t and len(t) >= 3]
        skipped = len(rows) - len(work)

        done = failed = 0
        t0 = time.time()

        def run_batch(batch: list) -> tuple[int, int]:
            vecs = embed_texts([t for _, t in batch])
            ok = bad = 0
            for (row_id, _), vec in zip(batch, vecs):
                if vec is None:
                    bad += 1
                    continue
                # RETRIED, BECAUSE THE FAILURE HERE IS TRANSPORT, NOT DATA.
                #
                # The first full migration lost seven rows to
                # "<StreamReset stream_id:13, error_code:1, remote_reset:True>" - the
                # server closing an HTTP/2 stream under a dozen concurrent writers. The
                # embedding was already computed and correct; only the write was dropped.
                # Left alone, each of those rows keeps a vector from the previous model
                # and stays a silent wrong answer inside an otherwise migrated store, so
                # a retry here is worth far more than the second it costs.
                for attempt in (1, 2, 3):
                    try:
                        (supabase.table(table).update({"embedding": vec})
                         .eq("id", row_id).execute())
                        ok += 1
                        break
                    except Exception as e:
                        if attempt == 3:
                            bad += 1
                            print(f"    {row_id}: {str(e)[:70]}")
            return ok, bad

        batches = [work[i:i + 20] for i in range(0, len(work), 20)]
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for ok, bad in ex.map(run_batch, batches):
                done += ok
                failed += bad
        total_done += done
        total_failed += failed
        print(f"  {table:24} embedded {done}, skipped {skipped} (nothing to embed), "
              f"failed {failed}  [{time.time() - t0:.0f}s]")

    if not go:
        print("\n  Nothing was changed. Re-run with --go.")
    else:
        print(f"\n  {total_done} row(s) now carry {EMBED_SPACE} vectors.")
        # A migration that lost rows is not a migration that succeeded. Said last, and
        # said plainly, because every row left behind answers future searches with a
        # vector from a model nothing queries any more - and nothing else will report it.
        if total_failed:
            print(f"  {total_failed} row(s) COULD NOT BE WRITTEN and still hold vectors "
                  f"from the previous model. Re-run to pick them up - until then those "
                  f"rows return nonsense to any search by meaning.")


if __name__ == "__main__":
    main()
