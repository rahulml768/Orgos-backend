"""Which SHAPE of site keeps breaking - counted across every audit that has run.

There are more sites than anyone can write a test for, so the useful question was never
"does this site work". It is "which structure have we not handled": a sitemap index, a
sitemap of PDFs, a locale redirect, a page built entirely in JavaScript. Each of those is
one fix that covers every site built that way, and each announces itself by tripping the
same rule on host after host.

self_check runs on every audit and appends its failures to storage/self_check.jsonl. This
reads that ledger and ranks the rules by how many DIFFERENT hosts hit them, because a rule
firing thirty times on one site is one bad site, and a rule firing once on thirty sites is
a structure worth a morning's work.

    python scripts/self_check_report.py [--days 7]
"""

import argparse
import collections
import json
import pathlib
import sys
from datetime import datetime, timedelta, timezone

LEDGER = pathlib.Path(__file__).resolve().parents[1] / "storage" / "self_check.jsonl"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=0, help="only runs from the last N days")
    args = ap.parse_args()

    if not LEDGER.exists():
        print("No failures recorded - every audit so far has passed its own checks.")
        return 0

    cutoff = (datetime.now(timezone.utc) - timedelta(days=args.days)) if args.days else None
    by_rule: dict[str, set] = collections.defaultdict(set)
    examples: dict[str, str] = {}
    total = 0
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if cutoff and datetime.fromisoformat(row["at"]) < cutoff:
            continue
        total += 1
        by_rule[row["rule"]].add(row["host"])
        examples.setdefault(row["rule"], row["detail"])

    if not total:
        window = f" in the last {args.days} days" if args.days else ""
        print(f"No failures recorded{window}.")
        return 0

    print(f"{total} failure(s) across {len({h for hs in by_rule.values() for h in hs})} site(s)\n")
    for rule, hosts in sorted(by_rule.items(), key=lambda kv: -len(kv[1])):
        print(f"{len(hosts):4} site(s)  {rule}")
        print(f"            e.g. {examples[rule][:100]}")
        print(f"            {', '.join(sorted(hosts)[:5])}"
              + (f" +{len(hosts) - 5} more" if len(hosts) > 5 else ""))
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
