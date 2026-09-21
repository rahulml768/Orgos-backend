"""Print an edge-case trace readably: prompts, tool calls, results, replies, checks.

python scripts/show_alex_edge_report.py storage/alex-edge-live/<file>.json [--full]
"""
import json
import sys

full = "--full" in sys.argv
width = 100_000 if full else 500
for p in [a for a in sys.argv[1:] if not a.startswith("--")]:
    r = json.load(open(p, encoding="utf-8"))
    print(f"=== {r['case']}  passed={r.get('passed')}  clear_day={r.get('clear_day')}  {r.get('error') or ''}")
    for t in r["turns"]:
        print("USER :", t["prompt"])
        for c in t["calls"]:
            flag = " [BLOCKED]" if c.get("blocked") else ""
            print(f"  -> {c['handler']}{flag} {json.dumps(c['args'], ensure_ascii=False)[:width]}")
            print(f"     = {json.dumps(c.get('result'), ensure_ascii=False, default=str)[:width]}")
        print("ALEX :", (t.get("reply") or "")[:width * 2])
    for c in r.get("checks", []):
        print(f"  [{'ok' if c['ok'] else 'FAIL'}] {c['check']} :: {str(c['detail'])[:width]}")
    print("  cleanup:", r.get("cleanup"))
    print()
