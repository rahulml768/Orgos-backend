"""Live routing test: Alex -> department -> Jordan -> Casey, on the real workspace.

WHAT THIS ANSWERS. Not "does a tool exist" - the unit tests cover that. Whether a founder's
sentence actually reaches the right people: a growth brief that should wake BOTH Marketing
and Sales, and a sales brief that should run research and then hand what it found to
outreach. Both are routing questions, and routing is a model decision, so the only honest
way to know is to run it.

NOTHING CAN SEND. Three locks, because one is a promise and three is a design:

  1. `email.send` and every campaign launch are refused at the integration layer, so even
     a tool that decided to send cannot reach a mailbox.
  2. Approvals created during the run are recorded and deleted afterwards - an approval
     waiting in the founder's queue is a side effect of testing, not a result.
  3. The mailbox is live and carries real clients. A test that sends one real email is a
     failed test whatever else it proved.

    python scripts/live_routing_sales.py            # both cases
    python scripts/live_routing_sales.py growth     # one case
"""
from __future__ import annotations

import asyncio
import io
import sys
import threading
import time

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

COMPANY_ID = "1a3ec55b-5064-4c76-9464-ce8670059736"

#: Anything that could leave the building. Matched on the capability name, not the
#: provider's, so a backend swap cannot quietly open one of these back up.
_FORBIDDEN = ("email.send", "email.reply", "send", "launch")

_seen: dict | None = None
_LOCK = threading.Lock()
_installed = [False]


def _record(bucket: str, value) -> None:
    if _seen is not None:
        _seen[bucket].append(value)


def _install() -> None:
    """Watch every dispatch point, and bolt the doors."""
    with _LOCK:
        if _installed[0]:
            return
        _installed[0] = True

        from app.agents.base import EmployeeAgent
        from app.agents.ceo.agent import CeoAgent
        from app.services.workflow.approval_service import ApprovalService

        emp_original = EmployeeAgent._dispatch_call
        alex_original = CeoAgent._execute_verified
        approval_original = ApprovalService.request_approval

        def emp_spy(self, name, args, delegations):
            role = self.node.get("role") or "?"
            _record("calls", (role, name))
            return emp_original(self, name, args, delegations)

        def alex_spy(self, name, args):
            _record("calls", ("alex", name))
            return alex_original(self, name, args)

        def approval_spy(self, company_id, title, type, payload, **kw):
            out = approval_original(self, company_id, title, type, payload, **kw)
            rid = (out or {}).get("id") if isinstance(out, dict) else None
            _record("approvals", {"id": rid, "title": str(title)[:70], "type": str(type)})
            return out

        EmployeeAgent._dispatch_call = emp_spy
        CeoAgent._execute_verified = alex_spy
        ApprovalService.request_approval = approval_spy

        # ── the doors ────────────────────────────────────────────────────────
        from app.services.integrations.integration_action_service import (
            IntegrationActionService,
        )

        action_original = IntegrationActionService.execute

        async def blocked(self, company_id, provider, action, args, **kw):
            low = str(action).lower()
            if any(f in low for f in _FORBIDDEN):
                _record("blocked", f"{provider}:{action}")
                return {"success": False,
                        "error": "blocked by the routing test - nothing sends here"}
            return await action_original(self, company_id, provider, action, args, **kw)

        IntegrationActionService.execute = blocked


async def _drive(message: str) -> str:
    from app.agents.ceo.agent import CeoAgent
    from app.repositories.company_repository import CompanyRepository

    company = CompanyRepository().find_one(id=COMPANY_ID)
    agent = CeoAgent(COMPANY_ID)
    out = []
    async for ev in agent.run_stream(company, [], message):
        if not isinstance(ev, dict):
            continue
        # THE REPLY ARRIVES AS `token`/`content`, and reading the wrong key is a silent
        # failure: the first run of this script reported an empty reply after 71 seconds
        # and looked like a product bug. It was 1239 token events nobody was collecting.
        if ev.get("type") == "token":
            out.append(str(ev.get("content") or ""))
        elif ev.get("type") == "action":
            _record("actions", str(ev.get("action"))[:160])
    return "".join(out)


def run_case(name: str, message: str) -> dict:
    global _seen
    _install()
    _seen = {"calls": [], "approvals": [], "blocked": [], "actions": []}

    print(f"\n{'=' * 78}\n  {name}\n  \u201c{message}\u201d\n{'=' * 78}")
    t0 = time.time()
    try:
        reply = asyncio.run(_drive(message))
    except Exception as e:
        print(f"  TURN RAISED: {type(e).__name__}: {str(e)[:200]}")
        reply = ""
    took = time.time() - t0

    calls = _seen["calls"]
    roles = []
    for role, _ in calls:
        if role not in roles:
            roles.append(role)

    print(f"\n  roles reached, in order: {' -> '.join(roles) or '(none)'}")
    print("  what ran:")
    for role, tool in calls:
        print(f"     {role:26} {tool}")
    if _seen["actions"]:
        print("  actions emitted:")
        for a in _seen["actions"]:
            print(f"     {a}")
    if _seen["blocked"]:
        print(f"  blocked sends: {_seen['blocked']}")
    if _seen["approvals"]:
        print("  approvals raised (removed below):")
        for a in _seen["approvals"]:
            print(f"     {a['type']:22} {a['title']}")
    print(f"\n  reply ({took:.0f}s): {' '.join(reply.split())[:260]}")

    return {"name": name, "roles": roles, "calls": calls,
            "approvals": _seen["approvals"], "blocked": _seen["blocked"]}


def cleanup(results: list) -> None:
    """Remove anything the test left in the founder's queue."""
    from app.db.client import supabase

    removed = 0
    for r in results:
        for a in r["approvals"]:
            if not a.get("id"):
                continue
            try:
                supabase.table("approvals").delete().eq("id", a["id"]).execute()
                removed += 1
            except Exception as e:
                print(f"  could not remove approval {a['id']}: {str(e)[:70]}")
    print(f"\n  cleanup: {removed} approval(s) removed")


CASES = {
    "growth": ("A growth brief - should wake more than one department",
               "mujhe apni company grow karni hai, kya kar sakte hain"),
    "sales": ("A sales brief - research should hand off to outreach",
              "find me B2B SaaS companies in India worth reaching out to, "
              "then draft the outreach for the best ones"),
}


def main() -> None:
    want = sys.argv[1:] or list(CASES)
    results = []
    for key in want:
        if key not in CASES:
            print(f"unknown case '{key}' - have: {', '.join(CASES)}")
            continue
        name, message = CASES[key]
        results.append(run_case(name, message))
    if results:
        cleanup(results)


if __name__ == "__main__":
    main()
