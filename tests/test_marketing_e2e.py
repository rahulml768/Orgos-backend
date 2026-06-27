"""
Marketing Department End-to-End Test
=====================================
Runs a BIG task through the full Marketing hierarchy:
  Taylor (Director) → delegates to Parker, Morgan, Kai, Logan

Traces EVERYTHING:
  - Every agent invocation + timing
  - Every tool call + args + result size
  - Memory loads + saves (count + content)
  - Token estimation (input/output)
  - Files produced (CSV/xlsx)
  - Delegation chain
  - Errors / fallbacks

Usage:
  cd OrgOsBackend
  py -m pytest tests/test_marketing_e2e.py -s -v --tb=short

Needs: GROQ_API_KEY (or GEMINI_API_KEY), SUPABASE_URL, SUPABASE_KEY in .env
       023_marketing_team_expansion.sql migrated
"""
import os
import sys
import json
import time
import functools
from datetime import datetime
from io import StringIO

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── Monkey-patch to trace everything ──────────────────────────────────────────

_TRACE: list[dict] = []
_MEM_OPS: list[dict] = []
_LLM_CALLS: list[dict] = []
_FILES: list[str] = []


def _patch_agents():
    """Wrap key methods on EmployeeAgent + AdsChannelAgent to collect traces."""
    from app.agents import base as _base

    orig_run = _base.EmployeeAgent.run
    orig_execute = _base.EmployeeAgent._execute
    orig_load_mem = _base.EmployeeAgent._load_memory
    orig_save_mem = _base.EmployeeAgent._save_memory
    orig_llm = _base.llm

    @functools.wraps(orig_run)
    def traced_run(self, task, context=""):
        role = self.node.get("role", "?")
        name = self.node.get("name", "?")
        entry = {
            "agent": name, "role": role, "depth": self.depth,
            "task": task[:200], "start": time.time(),
            "tools_called": [], "mem_loaded": False, "mem_saved": False,
        }
        _TRACE.append(entry)
        result = orig_run(self, task, context)
        entry["elapsed_s"] = round(time.time() - entry["start"], 2)
        entry["output_len"] = len(result.get("output", ""))
        entry["actions_count"] = len(result.get("actions", []))
        entry["delegations"] = [
            {"to": d.get("to"), "name": d.get("name"), "subtask": d.get("subtask", "")[:100]}
            for d in result.get("delegations", [])
        ]
        entry["artifacts"] = [
            f["name"] for a in (result.get("artifacts") or []) for f in a.get("files", [])
        ]
        _FILES.extend(entry["artifacts"])
        return result

    @functools.wraps(orig_execute)
    def traced_execute(self, name, args, delegations):
        t0 = time.time()
        result, action = orig_execute(self, name, args, delegations)
        elapsed = round(time.time() - t0, 2)
        role = self.node.get("role", "?")
        tool_entry = {
            "agent": role, "tool": name,
            "args_keys": list(args.keys()),
            "elapsed_s": elapsed,
            "result_size": len(json.dumps(result, default=str)),
            "success": result.get("success", "error" not in result),
        }
        if _TRACE:
            _TRACE[-1]["tools_called"].append(tool_entry)
        return result, action

    @functools.wraps(orig_load_mem)
    def traced_load_mem(self, task):
        block = orig_load_mem(self, task)
        role = self.node.get("role", "?")
        _MEM_OPS.append({
            "op": "load", "agent": role, "task": task[:80],
            "chars": len(block), "lines": block.count("\n") if block else 0,
        })
        if _TRACE:
            _TRACE[-1]["mem_loaded"] = True
            _TRACE[-1]["mem_load_chars"] = len(block)
        return block

    @functools.wraps(orig_save_mem)
    def traced_save_mem(self, task, output):
        orig_save_mem(self, task, output)
        role = self.node.get("role", "?")
        _MEM_OPS.append({
            "op": "save", "agent": role, "task": task[:80],
            "output_chars": len(output) if output else 0,
        })
        if _TRACE:
            _TRACE[-1]["mem_saved"] = True

    def traced_llm(messages, tools, temperature, max_tokens=None, *, tool_choice="auto"):
        t0 = time.time()
        resp = orig_llm(messages, tools, temperature, max_tokens, tool_choice=tool_choice)
        elapsed = round(time.time() - t0, 2)
        input_chars = sum(len(m.get("content", "")) for m in messages)
        output_chars = len(resp.choices[0].message.content or "") if resp.choices else 0
        tool_count = len(resp.choices[0].message.tool_calls or []) if resp.choices else 0
        _LLM_CALLS.append({
            "elapsed_s": elapsed,
            "input_chars": input_chars,
            "output_chars": output_chars,
            "tool_calls": tool_count,
            "tools_available": len(tools) if tools else 0,
            "temperature": temperature,
            "max_tokens": max_tokens,
        })
        return resp

    _base.EmployeeAgent.run = traced_run
    _base.EmployeeAgent._execute = traced_execute
    _base.EmployeeAgent._load_memory = traced_load_mem
    _base.EmployeeAgent._save_memory = traced_save_mem
    _base.llm = traced_llm

    try:
        from app.agents.marketing.ads_channel_base import AdsChannelAgent
        orig_auto = AdsChannelAgent._auto_save

        @functools.wraps(orig_auto)
        def traced_auto_save(self, summary):
            orig_auto(self, summary)
            _MEM_OPS.append({
                "op": "auto_save", "agent": self.ROLE,
                "summary": summary[:120],
            })

        AdsChannelAgent._auto_save = traced_auto_save
    except Exception:
        pass


# ── Report printer ────────────────────────────────────────────────────────────

def print_report(result: dict, wall_time: float, company_id: str = ""):
    print("\n" + "=" * 80)
    print("  MARKETING E2E TEST REPORT")
    print("=" * 80)

    print(f"\n  Wall time: {wall_time:.1f}s")
    print(f"  LLM calls: {len(_LLM_CALLS)}")
    total_input = sum(c["input_chars"] for c in _LLM_CALLS)
    total_output = sum(c["output_chars"] for c in _LLM_CALLS)
    est_input_tokens = total_input // 4
    est_output_tokens = total_output // 4
    print(f"  Est. tokens -- input: ~{est_input_tokens:,}  output: ~{est_output_tokens:,}  "
          f"total: ~{est_input_tokens + est_output_tokens:,}")
    total_llm_time = sum(c["elapsed_s"] for c in _LLM_CALLS)
    print(f"  LLM latency total: {total_llm_time:.1f}s  "
          f"avg: {total_llm_time / max(len(_LLM_CALLS), 1):.2f}s/call")

    print(f"\n{'─' * 80}")
    print("AGENT EXECUTION CHAIN:")
    print(f"{'─' * 80}")
    for i, t in enumerate(_TRACE):
        indent = "  " * t["depth"]
        status = "OK" if t.get("output_len", 0) > 50 else "SHORT"
        print(f"  {indent}[{i+1}] {t['agent']} ({t['role']}) depth={t['depth']}  "
              f"{t.get('elapsed_s', '?')}s  output={t.get('output_len', 0)} chars  [{status}]")
        if t.get("task"):
            print(f"  {indent}    Task: {t['task'][:120]}")
        for tc in t.get("tools_called", []):
            ok = "OK" if tc["success"] else "ERR"
            print(f"  {indent}    -> {tc['tool']}({', '.join(tc['args_keys'])}) "
                  f"{tc['elapsed_s']}s  result={tc['result_size']}B  [{ok}]")
        for d in t.get("delegations", []):
            print(f"  {indent}    >> delegated to {d['to']} ({d['name']}): {d['subtask'][:80]}")
        if t.get("artifacts"):
            print(f"  {indent}    FILES: {', '.join(t['artifacts'])}")

    print(f"\n{'─' * 80}")
    print("MEMORY OPERATIONS:")
    print(f"{'─' * 80}")
    loads = [m for m in _MEM_OPS if m["op"] == "load"]
    saves = [m for m in _MEM_OPS if m["op"] in ("save", "auto_save")]
    print(f"  Loads: {len(loads)}  Saves: {len(saves)}")
    for m in _MEM_OPS:
        if m["op"] == "load":
            print(f"    LOAD  {m['agent']:25s}  {m['chars']:5d} chars  {m['lines']:2d} lines")
        elif m["op"] == "save":
            print(f"    SAVE  {m['agent']:25s}  output={m['output_chars']:5d} chars")
        elif m["op"] == "auto_save":
            print(f"    AUTO  {m['agent']:25s}  {m['summary'][:80]}")

    print(f"\n{'─' * 80}")
    print("LLM CALL DETAILS:")
    print(f"{'─' * 80}")
    for i, c in enumerate(_LLM_CALLS):
        tc_info = f"  tool_calls={c['tool_calls']}" if c["tool_calls"] else ""
        print(f"  [{i+1:2d}] {c['elapsed_s']:5.2f}s  in={c['input_chars']:6d}  "
              f"out={c['output_chars']:5d}  tools={c['tools_available']}{tc_info}")

    print(f"\n{'─' * 80}")
    print("FILES PRODUCED ON DISK:")
    print(f"{'─' * 80}")
    from pathlib import Path
    storage = Path(__file__).resolve().parents[1] / "storage" / "research" / company_id
    if storage.exists():
        manifests = sorted(storage.rglob("manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        shown = 0
        for mf in manifests:
            if shown >= 12:
                print(f"    ... and {len(manifests) - shown} more deliverables")
                break
            try:
                import json as _j
                info = _j.loads(mf.read_text(encoding="utf-8"))
                title = info.get("title", "?")[:60]
                rtype = info.get("report_type", "?")
                rows_count = info.get("rows", "?")
                file_names = [f"{fi['name']} ({fi.get('size_bytes', '?')}B)" for fi in info.get("files", [])]
                print(f"    [{rtype}] {title}")
                print(f"           files: {', '.join(file_names)}")
                print(f"           rows: {rows_count}")
                csv_file = mf.parent / "table.csv"
                if not csv_file.exists():
                    csv_file = mf.parent / "comparison.csv"
                if not csv_file.exists():
                    csv_file = mf.parent / "findings.csv"
                if csv_file.exists():
                    lines = csv_file.read_text(encoding="utf-8").strip().split("\n")
                    for line in lines[:3]:
                        print(f"           | {line[:120]}")
                    if len(lines) > 3:
                        print(f"           | ... ({len(lines) - 3} more rows)")
                shown += 1
            except Exception:
                pass
    else:
        print("    (no storage directory found)")

    print(f"\n{'─' * 80}")
    print("FINAL OUTPUT (first 2000 chars):")
    print(f"{'─' * 80}")
    print(result.get("output", "(empty)")[:2000])
    print(f"\n{'=' * 80}\n")


# ── The actual test ───────────────────────────────────────────────────────────

def _find_taylor(company_id: str) -> dict | None:
    """Find Taylor (marketing_director) in the DB for this company."""
    from app.db.client import supabase
    rows = (
        supabase.table("department_employees")
        .select("id, name, role, department_id, parent_id, system_prompt, field, is_active")
        .eq("role", "marketing_director")
        .eq("is_active", True)
        .execute()
        .data or []
    )
    for r in rows:
        dept = supabase.table("departments").select("company_id").eq("id", r["department_id"]).execute()
        if dept.data and dept.data[0]["company_id"] == company_id:
            return r
    return None


BIG_TASK = """
Company: Riyash Pvt Ltd
Product: AI workflow automation for Indian SMBs (Rs 2,999-9,999/month)
ICP: 10-50 employee companies in Mumbai/Pune — founders or ops heads
Paid budget CAP: Rs 75,000/month (hard cap, never exceed)
Primary KPI: qualified product demos booked
Competitors: Zoho CRM automation, HubSpot workflows, Make.com

EXECUTE THE FOLLOWING (not just advise — produce real deliverables):

1) Quick market scan on B2B SaaS demand gen for India SMBs 2026
2) Competitor positioning scan on the 3 competitors above
3) Design a 30-day campaign plan: channel mix (Meta + Google), budget split, timeline
4) Delegate to Kai: Meta campaign structure + 2-3 creative variants for lead gen
5) Delegate to Logan: Google Search keyword plan + RSA ads for demo bookings
6) Set KPIs as trackable OKRs

Produce Excel/CSV files for every deliverable. Save key learnings to memory.
"""


def run_test():
    from dotenv import load_dotenv
    load_dotenv()

    TEST_COMPANY_ID = "803fdd84-81d3-47e0-a858-bf4e8bbbd06d"
    company_id = TEST_COMPANY_ID

    _patch_agents()

    from app.agents.registry import agent_for

    taylor = _find_taylor(company_id)
    if not taylor:
        print("\n[ERROR] Taylor (marketing_director) not found in DB.")
        print("Run 023_marketing_team_expansion.sql migration first.")
        return

    print(f"\n{'=' * 80}")
    print(f"  STARTING: Marketing E2E Test")
    print(f"  Company: {company_id}")
    print(f"  Director: {taylor.get('name')} (id={taylor['id']})")
    print(f"  Time: {datetime.now().isoformat()}")
    print(f"{'=' * 80}\n")
    print(f"TASK:\n{BIG_TASK.strip()}\n")
    print("Running... (this may take 60-180s depending on LLM latency)\n")

    agent = agent_for(company_id, taylor, depth=0)

    t0 = time.time()
    result = agent.run(BIG_TASK.strip())
    wall = time.time() - t0

    print_report(result, wall, company_id)

    return result, wall


if __name__ == "__main__":
    run_test()
