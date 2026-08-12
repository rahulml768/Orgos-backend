"""Strip competitors nobody researched out of brand profiles already on file.

Backfill for the provenance rule the Brand Strategist now enforces at write time
(`_verified_competitors`): a competitor survives only if the search config carries it
(the founder typed it, or a crawl recorded it) or a previous run listed it in
`meta.competitors_analysed`. Anything else was the model filling a gap in the prompt.

Why a backfill is needed: profiles written before that rule already carry the invented
names, and every writer, landing page and demand-gen brief positions against that list -
so the invention keeps being treated as fact long after the code stopped producing it.

    python scripts/clean_unresearched_competitors.py            # dry run, prints the diff
    python scripts/clean_unresearched_competitors.py --apply    # writes

Rows are edited in place rather than re-saved through the strategist: this is a
correction to a profile, not a new strategy, so the version must not bump.
"""

import json
import sys

from app.db.client import supabase
from app.agents.marketing.brand_strategist import BrandStrategist

APPLY = "--apply" in sys.argv
keys = BrandStrategist._competitor_keys


def main() -> int:
    companies = supabase.table("companies").select("id,name").execute().data or []
    touched = 0

    for c in companies:
        cid, cname = c["id"], c["name"]
        cfg = (supabase.table("search_config").select("competitors")
               .eq("company_id", cid).execute().data or [])
        known = (cfg[0] or {}).get("competitors") if cfg else None

        rows = (supabase.table("memories").select("id,content,created_at")
                .eq("company_id", cid).eq("memory_type", "brand_profile")
                .order("created_at", desc=True).execute().data or [])

        for row in rows:
            content = row["content"] or ""
            # The stored content is a human prefix followed by the profile JSON - keep the
            # prefix byte-for-byte so nothing downstream that greps for it changes meaning.
            i = content.find("{")
            if i < 0:
                continue
            prefix, body = content[:i], content[i:]
            try:
                profile = json.loads(body)
            except Exception:
                continue

            allowed: set[str] = set()
            analysed = (profile.get("meta") or {}).get("competitors_analysed") or []
            for name in list(known or []) + list(analysed):
                allowed |= keys(str(name))

            matrix = [m for m in (profile.get("competitor_matrix") or []) if isinstance(m, dict)]
            keep_matrix = [m for m in matrix if keys(str(m.get("competitor"))) & allowed]
            drop_matrix = [m.get("competitor") for m in matrix if m not in keep_matrix]

            listed = list(profile.get("competitors") or [])
            keep_listed = [n for n in listed if keys(str(n)) & allowed]
            drop_listed = [n for n in listed if n not in keep_listed]

            if not drop_matrix and not drop_listed:
                continue

            touched += 1
            print(f"\n{cid[:8]} {cname}  (profile {row['created_at'][:10]})")
            print(f"  provenance     : search_config={known} analysed={analysed}")
            print(f"  matrix REMOVE  : {drop_matrix}")
            print(f"  matrix KEEP    : {[m.get('competitor') for m in keep_matrix]}")
            print(f"  list   REMOVE  : {drop_listed}")
            print(f"  list   KEEP    : {keep_listed}")

            if APPLY:
                profile["competitor_matrix"] = keep_matrix
                profile["competitors"] = keep_listed
                supabase.table("memories").update(
                    {"content": prefix + json.dumps(profile, ensure_ascii=False)}
                ).eq("id", row["id"]).execute()
                print("  -> written")

    print(f"\n{'APPLIED to' if APPLY else 'DRY RUN -'} {touched} profile(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
