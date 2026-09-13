"""How a message routes, measured instead of guessed.

WHY THIS EXISTS. The router is a language model, so the same sentence routes differently on
different runs - measured here on the real workspace: one brief went to `delegate` on one
run and `coordinate` on the next, with no code change between them. Judging a routing fix
by running a full turn once is therefore worthless, and a full turn costs minutes; the
router alone is one call and costs about a second.

So this runs only the decision, N times per message, and prints the split. A fix that helps
moves the split. A fix that does nothing leaves it where it was, which is exactly what a
single run cannot tell you.

    python scripts/route_stability.py              # every case, 8 runs each
    python scripts/route_stability.py --runs 12
    python scripts/route_stability.py --runs 6 sales
"""
from __future__ import annotations

import collections
import io
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

COMPANY_ID = "1a3ec55b-5064-4c76-9464-ce8670059736"

#: message -> what a correct route looks like, and why.
CASES = {
    "sales": (
        "find me B2B SaaS companies in India worth reaching out to, then draft the "
        "outreach for the best ones",
        "delegate",
        "asks for artefacts - a researched list and drafted emails - which only a "
        "specialist's tools can produce",
    ),
    "growth": (
        "mujhe apni company grow karni hai, kya kar sakte hain",
        "coordinate",
        "asks what we should do, not for a thing - alignment across teams is the answer",
    ),
    "handoff": (
        "how should marketing hand leads over to sales",
        "coordinate",
        "a question about the seam between two teams - no artefact is being asked for",
    ),
    "leads_only": (
        "get me 20 D2C brands in India we could sell to",
        "delegate",
        "one artefact, one craft - the SDR's lead list",
    ),
}


def _one(message: str) -> tuple[str, str]:
    from app.agents.intent_router import IntentRouter
    from app.repositories.agent_repository import AgentRepository
    from app.repositories.department_repository import DepartmentRepository

    depts = DepartmentRepository().get_by_company(COMPANY_ID) or []
    agents = []
    for d in depts:
        agents += AgentRepository().get_by_department(d["id"]) or []
    try:
        d = IntentRouter().route(message, [], departments=depts, agents=agents)
        return d.action, ",".join(d.departments or []) or (d.department or "")
    except Exception as e:
        return f"ERROR:{type(e).__name__}", str(e)[:60]


def main() -> None:
    args = sys.argv[1:]
    runs = 8
    if "--runs" in args:
        i = args.index("--runs")
        runs = int(args[i + 1])
        del args[i:i + 2]
    want = args or list(CASES)

    for key in want:
        if key not in CASES:
            print(f"unknown case '{key}' - have: {', '.join(CASES)}")
            continue
        message, expected, why = CASES[key]
        print(f"\n  {key}  ({runs} runs)")
        print(f"    \u201c{message}\u201d")
        print(f"    want: {expected} - {why}")

        with ThreadPoolExecutor(max_workers=4) as pool:
            outs = list(pool.map(lambda _: _one(message), range(runs)))

        counts = collections.Counter(a for a, _ in outs)
        where = collections.Counter(w for a, w in outs if w)
        hit = counts.get(expected, 0)
        bar = "#" * hit + "." * (runs - hit)
        print(f"    got : {hit}/{runs} {bar}")
        for action, n in counts.most_common():
            mark = "  <- wanted" if action == expected else ""
            print(f"           {action:18} {n}{mark}")
        if where:
            print(f"           teams: {dict(where)}")


if __name__ == "__main__":
    main()
