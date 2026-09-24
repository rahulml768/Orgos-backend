"""Does the job file actually reach the people doing the work? Run it and look.

Runs REAL turns against the real workspace (real router, real specialists, real models)
and prints, for every agent the turn reached, whether the founder's own sentence was in
front of it - plus what the team recorded while working.

SAFETY. Anything outward-facing is blocked at the tool boundary for the whole run: no
post, no send, no email, no schedule, no publish. The blocks are printed at the end, so a
run that tried to send something says so rather than hiding it.

    venv/Scripts/python.exe scripts/live_job_file.py            # all scenarios
    venv/Scripts/python.exe scripts/live_job_file.py comment    # one of them
"""
from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

COMPANY_ID = "1a3ec55b-5064-4c76-9464-ce8670059736"

#: Nothing in this harness may reach the outside world.
ALLOWED = {
    "add_to_job_file", "delegate_to", "consult_teammate", "consult_department",
    "clarify", "recall", "web_search", "search_web", "deep_research", "open_toolkit",
    "plan_work", "decompose_task", "get_brand_strategy", "read_file",
    "write_social_posts", "write_landing_page", "write_ad_copy", "draft_reply",
    "community_reply", "adapt_posts_for_platforms",
}

_seen: list[dict] = []      # every system prompt built during the turn
_blocked: list[str] = []    # outward-facing tools this harness refused
_spoken: list[dict] = []    # cross-team session turns (plain LLM calls, not agent runs)


def _install_spies() -> None:
    import app.agents.base as base

    original_prompt = base.EmployeeAgent._system_prompt

    def spy_prompt(self, context: str = "", memory: str = "") -> str:
        built = original_prompt(self, context, memory)
        _seen.append({
            "name": self.node.get("name") or "?",
            "role": (self.node.get("role") or "?").replace("_", " "),
            "prompt": built,
        })
        return built

    base.EmployeeAgent._system_prompt = spy_prompt

    original_execute = base.EmployeeAgent._execute

    def guarded_execute(self, name: str, args: dict, delegations: list):
        if name not in ALLOWED:
            _blocked.append(f"{self.node.get('name')} → {name}")
            return (
                {"error": "This harness blocks outward-facing tools. Produce the draft "
                          "itself and hand it back as text."},
                {"type": "error", "tool": name, "harness_blocked": True},
            )
        return original_execute(self, name, args, delegations)

    base.EmployeeAgent._execute = guarded_execute
    # Keep QA conversations out of long-term company memory.
    base.EmployeeAgent._save_memory = lambda *a, **k: None
    base.EmployeeAgent._remember_workflow = lambda *a, **k: None

    # The cross-team working session is not an agent loop - it is bare LLM calls made by
    # _speak inside _coordinate_departments - so the prompt spy above never sees it.
    import app.agents.ceo.agent as ceo
    ceo.CeoAgent._save_response_memory = lambda *a, **k: None
    import app.services.chat_service as chat
    chat._capture_turn = lambda *a, **k: None
    original_dispatch = ceo.CeoAgent._dispatch_tool

    def guarded_dispatch(self, name, args):
        handler, _ = self._expand_family_call(name, dict(args))
        if handler not in {"delegate_to_specialist", "delegate_to_department",
                            "coordinate_departments", "search_memory", "recall_conversations"}:
            _blocked.append(f"Alex → {handler}")
            return {"error": "QA permits delegation and context reads only."}, {}
        return original_dispatch(self, name, args)

    ceo.CeoAgent._dispatch_tool = guarded_dispatch

    original_call = ceo._llm_call

    def spy_call(*args, **kwargs):
        msgs = kwargs.get("messages") or (args[1] if len(args) > 1 else []) or []
        system = next((m.get("content", "") for m in msgs if m.get("role") == "system"), "")
        user = next((m.get("content", "") for m in msgs if m.get("role") == "user"), "")
        if "LIVE cross-team working session" in system:
            _spoken.append({"who": system[:90], "sees_job_file": "JOB FILE" in user,
                            "user": user})
        return original_call(*args, **kwargs)

    ceo._llm_call = spy_call


async def _drive(agent, company: dict, message: str, history=None) -> str:
    out = []
    actions = []
    async for ev in agent.run_stream(company, history or [], message):
        if isinstance(ev, dict) and ev.get("type") == "error":
            raise RuntimeError(ev.get("message") or str(ev))
        if isinstance(ev, dict) and ev.get("type") == "token":
            out.append(ev.get("content") or "")
        if isinstance(ev, dict) and ev.get("type") == "action":
            actions.append(ev.get("action"))
    reply = "".join(out)
    trace = Path(__file__).resolve().parents[1] / "storage" / "job-file-live-turns.jsonl"
    with trace.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"request": message, "reply": reply, "actions": actions},
                                ensure_ascii=False, default=str) + "\n")
    assert reply.strip(), "Alex returned no reply"
    assert "Correction: nothing was actually changed" not in reply, "Draft incorrectly flagged as a side effect"
    return reply


def _report(message: str, must_survive: list[str]) -> None:
    """Print what each agent saw. `must_survive` are the founder's own words that the
    handoffs must not have dropped."""
    print(f"\n  Agents reached: {len(_seen)}")
    for row in _seen:
        prompt = row["prompt"]
        has_file = "JOB FILE" in prompt
        verbatim = message[:60] in prompt
        kept = [w for w in must_survive if w.lower() in prompt.lower()]
        assert has_file and verbatim and len(kept) == len(must_survive), row["name"]
        print(f"    - {row['name']} ({row['role']}): job file={has_file} "
              f"founder's sentence={verbatim} kept={kept or 'NONE'}")
        # Only the job file's own sections - the rest of the prompt is the agent's
        # standing instructions and is not what this is measuring.
        inside = False
        for line in prompt.splitlines():
            stripped = line.strip()
            if stripped.startswith(("WHO IS DOING WHAT", "DECISIONS AND RULES",
                                    "DELIVERED SO FAR", "OPEN - ONLY THE FOUNDER")):
                inside = True
                print(f"        [{stripped.split(' (')[0]}]")
                continue
            if stripped.startswith("HOW TO USE THIS FILE"):
                inside = False
            if inside and stripped.startswith("- "):
                print(f"          {stripped[:140]}")


def scenario_parallel(company: dict) -> None:
    """Two specialists working at once, and a condition Alex has to carry to both."""
    from app.agents.ceo.agent import CeoAgent

    message = ("enterprise buyers ke liye pricing page ka copy likho aur ek header image "
               "bhi banao - kahin bhi discount ya sale ka zikr mat karna")
    print("\n" + "=" * 100)
    print(f"SCENARIO parallel: {message}")
    agent = CeoAgent(COMPANY_ID)
    reply = asyncio.run(_drive(agent, company, message))
    _report(message, ["discount", "enterprise"])
    _print_job(agent)
    print(f"\n  Alex's reply ({len(reply)} chars): {reply[:400]}")


def scenario_comment(company: dict) -> None:
    """The case the removed one-off paste existed for: Alex's tool argument drops the
    subject, and the specialist should still know what the reply is about."""
    from app.agents.ceo.agent import CeoAgent

    message = "kisi ne pricing ke baare mein comment kiya, reply draft karo"
    print("\n" + "=" * 100)
    print(f"SCENARIO comment: {message}")
    agent = CeoAgent(COMPANY_ID)
    reply = asyncio.run(_drive(agent, company, message))
    _report(message, ["pricing", "comment"])
    assert _seen, "Comment draft never reached a specialist"
    _print_job(agent)
    print(f"\n  Alex's reply ({len(reply)} chars): {reply[:600]}")


def scenario_followup(company: dict) -> None:
    """A follow-up that means nothing on its own - it only works if what the team
    decided on the previous turn came with it."""
    from app.agents.ceo.agent import CeoAgent
    from app.agents.job_file import JobFile

    first = ("enterprise buyers ke liye LinkedIn post likho. Topic: AI teams evaluate "
             "karte waqt reliability aur human oversight kyun matter karte hain. "
             "End with: Aapki team ke liye sabse important evaluation criterion kya hai? "
             "Koi discount mention mat karna. Sirf draft chahiye.")
    print("\n" + "=" * 100)
    print(f"SCENARIO followup, turn 1: {first}")
    agent = CeoAgent(COMPANY_ID)
    first_reply = asyncio.run(_drive(agent, company, first))
    # Through the real persistence hook, so this exercises what the chat service stores
    # on the assistant message rather than a shortcut around it.
    from app.services.chat_service import _attach_job_file
    persisted = _attach_job_file({}, agent).get("job_file") or {"entries": []}
    print(f"  Turn 1 recorded {len(persisted['entries'])} entries for later turns:")
    for e in persisted["entries"]:
        print(f"    [{e['kind']}] {e['by']}: {e['text'][:110]}")

    _seen.clear()
    history = [
        {"role": "user", "content": first},
        {"role": "assistant", "content": first_reply, "metadata": {"job_file": persisted}},
    ]
    second = "ab isko chhota karo"
    print(f"\nSCENARIO followup, turn 2: {second}")
    agent2 = CeoAgent(COMPANY_ID)
    agent2._prior_job = JobFile.latest_persisted(history)
    reply = asyncio.run(_drive(agent2, company, second, history))
    assert first in agent2._job.render(), "Follow-up lost the founder's original constraints"
    assert len(reply.split()) < len(first_reply.split()), "Shortening produced a longer reply"
    _report(second, ["discount", "enterprise"])
    print(f"\n  Alex's reply ({len(reply)} chars): {reply[:400]}")


def _print_job(agent) -> None:
    job = getattr(agent, "_job", None)
    if job is None:
        print("  (no job file on the agent)")
        return
    entries = job.entries()
    print(f"\n  Job file after the turn - {len(entries)} entries:")
    for e in entries:
        target = f" → {e.get('to')}" if e.get("to") else ""
        print(f"    [{e['kind']}] {e['by']}{target}: {e['text'][:110]}")


def scenario_multi(company: dict) -> None:
    """Two departments on one request - the cross-team session, where the specialists are
    furthest from the founder and used to see only Alex's summary of them."""
    from app.agents.ceo.agent import CeoAgent

    # Deliberately needs no fact we do not have: asking for anything priced makes Alex
    # stop and ask the founder first (correct, but it never reaches the two teams).
    message = ("marketing aur sales dono milke kaam karein - marketing ek LinkedIn launch "
               "post likhe aur sales ek chhota outreach message banaye. dono ek hi "
               "positioning aur ek hi call-to-action use karein, aur price kahin mention "
               "nahi karna")
    print("\n" + "=" * 100)
    print(f"SCENARIO multi-department: {message}")
    agent = CeoAgent(COMPANY_ID)
    reply = asyncio.run(_drive(agent, company, message))
    _report(message, ["positioning", "price"])
    print(f"\n  Cross-team session turns: {len(_spoken)}")
    for row in _spoken:
        print(f"    - sees job file={row['sees_job_file']} | {row['who'][:80]}")
    if _spoken:
        first = _spoken[0]["user"]
        idx = first.find("THE REQUEST, WORD FOR WORD")
        print(f"\n  What a cross-team specialist actually reads:\n    "
              f"{first[idx:idx + 320] if idx >= 0 else '(no job file in the prompt)'}")
    _print_job(agent)
    print(f"\n  Alex's reply ({len(reply)} chars): {reply[:500]}")


def scenario_multi_direct(company: dict) -> None:
    """The cross-team session itself, called directly.

    Alex's ask-first gate stops a two-team request that needs a fact we do not have - the
    right behaviour, and it means routing never reaches this path. Supplying the missing
    facts here would mean inventing the founder's positioning and having it captured as
    real, so the session is invoked with the founder's sentence in the job file exactly as
    Alex would have left it.
    """
    from app.agents.ceo.agent import CeoAgent
    from app.agents.job_file import JobFile

    message = ("marketing aur sales dono milke kaam karein - ek hi positioning aur ek hi "
               "call-to-action use karein, aur price kahin mention nahi karna")
    print("\n" + "=" * 100)
    print(f"SCENARIO multi-department (direct): {message}")
    agent = CeoAgent(COMPANY_ID)
    agent._current_user_message = message
    agent._job = JobFile.open(message, requested_by="the founder")
    result, action = agent._coordinate_departments({
        "task": "Marketing writes the launch post, sales writes the outreach message",
        "departments": ["Marketing", "Sales"],
    })
    assert _spoken and all(row["sees_job_file"] and message in row["user"] for row in _spoken)
    assert all("WHO IS DOING WHAT" in row["user"] for row in _spoken)
    print(f"\n  Cross-team session turns: {len(_spoken)}")
    for row in _spoken:
        print(f"    - sees job file={row['sees_job_file']} | {row['who'][:80]}")
    if _spoken:
        first = _spoken[0]["user"]
        idx = first.find("THE REQUEST, WORD FOR WORD")
        print(f"\n  What a cross-team specialist actually reads:\n    "
              f"{first[idx:idx + 300] if idx >= 0 else '(no job file in the prompt)'}")
    _print_job(agent)
    print(f"\n  Participants: {result.get('participants')}")
    print(f"  Synthesis ({len(result.get('synthesis') or '')} chars): "
          f"{(result.get('synthesis') or '')[:300]}")


SCENARIOS = {
    "parallel": scenario_parallel,
    "comment": scenario_comment,
    "followup": scenario_followup,
    "multi": scenario_multi,
    "multi_direct": scenario_multi_direct,
}


def main() -> None:
    import logging
    logging.disable(logging.INFO)
    _install_spies()
    from app.repositories.company_repository import CompanyRepository
    company = CompanyRepository().get_by_id(COMPANY_ID)
    print(f"Company: {company.get('name')}")

    picked = [a for a in sys.argv[1:] if a in SCENARIOS] or list(SCENARIOS)
    failures = []
    for name in picked:
        _seen.clear()
        _spoken.clear()
        try:
            SCENARIOS[name](company)
        except Exception as e:
            failures.append(name)
            print(f"  SCENARIO {name} raised {type(e).__name__}: {e}")

    print("\n" + "=" * 100)
    print(f"Outward-facing tools blocked by this harness: {_blocked or 'none attempted'}")
    print(f"Scenarios passed: {len(picked) - len(failures)}/{len(picked)}; failures: {failures}")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
