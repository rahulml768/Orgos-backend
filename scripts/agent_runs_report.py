"""Read agent_runs: the latest requests, or one request's whole delegation chain.

    python scripts/agent_runs_report.py                 # last 15 requests, with failures marked
    python scripts/agent_runs_report.py <run_id>        # every tool call of one request, in order
    python scripts/agent_runs_report.py --failures      # the last 30 tool calls that failed
"""
import sys
from collections import OrderedDict

sys.path.insert(0, ".")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from app.db.client import supabase

COLS = "created_at,run_id,agent_role,agent_name,depth,tool,target_role,detail,ok,duration_ms,error"


def line(r):
    mark = " " if r["ok"] else "!"
    who = f"{r.get('agent_name') or r.get('agent_role') or '?'}"
    to = f" -> {r['target_role']}" if r.get("target_role") else ""
    brief = f"  \"{r['detail']}\"" if r.get("detail") else ""
    err = f"  ERROR: {r['error']}" if r.get("error") else ""
    return f"{mark} {r['created_at'][11:19]} {'  ' * (r.get('depth') or 0)}{who}: {r['tool']}{to} ({r['duration_ms']} ms){brief}{err}"


def main(argv):
    if argv and argv[0] == "--failures":
        rows = supabase.table("agent_runs").select(COLS).eq("ok", False).order("created_at", desc=True).limit(30).execute().data
        print("\n".join(line(r) for r in rows) or "no failures recorded")
    elif argv:
        rows = supabase.table("agent_runs").select(COLS).eq("run_id", argv[0]).order("created_at").execute().data
        print("\n".join(line(r) for r in rows) or "no rows for that run id")
    else:
        rows = supabase.table("agent_runs").select(COLS).order("created_at", desc=True).limit(600).execute().data
        runs = OrderedDict()
        for r in rows:
            runs.setdefault(r["run_id"] or "-", []).append(r)
        for run_id, rs in list(runs.items())[:15]:
            bad = sum(1 for r in rs if not r["ok"])
            print(f"{run_id}  {rs[-1]['created_at'][:19]}  {len(rs)} calls  {bad} failed  "
                  f"{sum(r['duration_ms'] for r in rs) // 1000}s of tool time")


if __name__ == "__main__":
    main(sys.argv[1:])
