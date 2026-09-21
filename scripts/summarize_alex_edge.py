"""One line per edge-case report: pass/fail, failed checks, and any blocked tool calls.

python scripts/summarize_alex_edge.py            # every report in storage/alex-edge-live
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
files = [Path(a) for a in sys.argv[1:] if not a.startswith("--")] or sorted(
    (ROOT / "storage" / "alex-edge-live").glob("*.json"), key=lambda p: p.stat().st_mtime)

latest: dict[str, Path] = {}
for f in files:
    try:
        latest[json.loads(f.read_text(encoding="utf-8"))["case"]] = f
    except Exception:
        continue

blocked_all: dict[str, int] = {}
for case, f in latest.items():
    r = json.loads(f.read_text(encoding="utf-8"))
    failed = [c["check"] for c in r.get("checks", []) if not c["ok"]]
    blocked = [c["handler"] for t in r.get("turns", []) for c in t["calls"] if c.get("blocked")]
    for b in blocked:
        blocked_all[b] = blocked_all.get(b, 0) + 1
    state = "PASS" if r.get("passed") else ("ERROR" if r.get("error") else "FAIL")
    print(f"{state:5} {case:34} {r.get('elapsed_seconds', '?'):>6}s "
          f"{('blocked: ' + ','.join(sorted(set(blocked)))) if blocked else ''}")
    for c in r.get("checks", []):
        if not c["ok"]:
            print(f"        - {c['check']}: {str(c['detail'])[:220]}")
    if r.get("error"):
        print(f"        ! {r['error']}")
    bad = [c for c in r.get("cleanup", []) if not c.get("ok")]
    if bad:
        print(f"        ! cleanup failed: {bad}")

print(f"\n{sum(1 for f in latest.values() if json.loads(f.read_text(encoding='utf-8')).get('passed'))}"
      f"/{len(latest)} cases pass")
if blocked_all:
    print("tool calls the guard blocked (writes a case did not allow):", blocked_all)
