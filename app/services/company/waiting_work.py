"""Work that stopped on the founder, held open until they answer, then finished.

A specialist that needed something only the founder knows - a partner's name, a date, a
decision - was told to stop rather than invent it, and it did: it wrote "I need X" into its
reply and the run ended. Nothing held the question. An answer given in the same chat a minute
later usually worked, because Alex could read back what had been asked; an answer given in
another chat, on Slack, or the next day found no work to go back to, and the founder had to
ask for the whole thing again.

So the stop is kept as an open request, on the same path every department question to the
founder already takes (department_signals, decision "escalate"): it sits in Alex's context
until answered, Alex resolves it with the founder's words, and resolving it hands the
original task back to the same person with the answer - run in the background and posted
into the chat the work came from.

Only work started from a chat is held here. Plan steps and routines record what they need
from the founder in their own runs.
"""

from __future__ import annotations

import re
import threading

from app.core.logger import get_logger

log = get_logger(__name__)

#: The department_signals kind for a stopped piece of chat work.
WORK_WAITING = "WORK_WAITING"

#: How every specialist is told to write a value it does not have (EmployeeAgent's rules,
#: and _clarify when the director cannot answer either). A marker the prompt prescribes
#: word for word, so code can tell "done" from "done except what only the founder knows" -
#: measured live, a post that needed the partner's name came back with this line and was
#: counted as delivered, and the only trace of the question was Alex's reply.
MARKER = "Needs your input:"
# The item ends where the line does, or where the marker sat inside something - bold, a
# bracket, a table cell - so "with **Needs your input: partner name** on board" is the name.
_MARKED = re.compile(re.escape(MARKER) + r"[*_]*\s*([^\n*\]\)|]+)")


def missing_in(output: str) -> list[str]:
    """Each thing the work says it still needs from the founder, in order, once."""
    seen, out = set(), []
    for m in _MARKED.finditer(output or ""):
        item = m.group(1).strip().strip("*_`").strip().lstrip("-•* ").strip()
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item[:200])
    return out


def from_run(company_id: str, result: dict, *, agent, node: dict, department: str,
             task: str, session_id: str | None, founder_said: str = "") -> dict | None:
    """After a hand-off: hold the work open if it came back waiting on the founder."""
    # The agent's own lines say it best; the director's short list stands in when there are
    # none. Both together said the same two things twice, in different words.
    missing = missing_in(str((result or {}).get("output") or ""))
    stopped = str(getattr(agent, "_needs_founder", "") or "").strip()
    if not missing and stopped:
        missing = [stopped]
    if not missing:
        return None
    return record(company_id, node=node, agent_id=node.get("id"), department=department,
                  task=task, missing="; ".join(missing), session_id=session_id,
                  founder_said=founder_said)


def close_finished(company_id: str, *, department: str, session_id: str | None,
                   founder_said: str, request_id: str = "") -> list[str]:
    """Close what this team was waiting on in this chat, now that it delivered.

    Measured live: the founder answered in the same chat, Alex handed the work straight back
    with the answer in that turn, and the post came back right - but the request stayed open,
    so the next day Alex could raise a question already answered, and the answer was never
    kept. Matched on the TEAM, not the person: the second hand-off went to the department's
    director, who passed it to the same specialist, and a match on role missed it. The team
    that stopped, in the chat where it stopped, delivering without a gap, is that work
    finished. Answered in ANOTHER chat, nothing here can tell which request it was - so Alex
    names it on the hand-off (finishes_request) and that one is closed too, wherever it was
    raised, if it is this company's open waiting work. Returns the ids closed."""
    if not department:
        return []
    from app.repositories.department_signal_repository import DepartmentSignalRepository
    store = DepartmentSignalRepository()
    closed = []
    for row in store.open_requests(company_id):
        p = row.get("payload") or {}
        if row.get("kind") != WORK_WAITING:
            continue
        named = bool(request_id) and str(row.get("id")) == str(request_id)
        here = (bool(session_id) and row.get("department") == department
                and p.get("session_id") == session_id)
        if not (named or here):
            continue
        note = " ".join(str(founder_said or "").split())[:1000] or "Answered in the chat."
        if store.answer(str(row.get("id")), company_id, note):
            _remember(company_id, p, note)
            close_task(company_id, p)
            closed.append(str(row.get("id")))
    return closed


def attach_task(company_id: str, row: dict, task_id: str) -> None:
    """Remember which work item the request holds open, so finishing it can close that too."""
    from app.repositories.department_signal_repository import DepartmentSignalRepository
    payload = {**(row.get("payload") or {}), "task_id": task_id}
    DepartmentSignalRepository().amend(str(row.get("id")), company_id, {"payload": payload})
    row["payload"] = payload


def close_task(company_id: str, payload: dict) -> None:
    """The work item the stopped run left open is done once its work is."""
    task_id = str((payload or {}).get("task_id") or "")
    if not task_id:
        return
    try:
        from datetime import datetime, timezone
        from app.repositories.task_repository import TaskRepository
        TaskRepository().update(task_id, company_id, {
            "status": "done", "completed_at": datetime.now(timezone.utc).isoformat()})
    except Exception as e:
        log.debug(f"waiting work item {task_id} not closed: {e}")


def note_for_alex(row: dict, name: str) -> str:
    """What Alex is told when a hand-off came back waiting on the founder."""
    missing = str((row.get("payload") or {}).get("missing") or "")
    return (f"\n\n{name.upper()} IS WAITING ON THE FOUNDER FOR: {missing}. This is held open "
            f"as request {row.get('id')}. Show what {name} did, then ask the founder for exactly "
            "these, in one line. When they answer - in this chat or any other - resolve it "
            f"(kind=department_request, id={row.get('id')}, note=their words) and the work goes "
            f"back to {name} to finish. Do not fill any of it in yourself.")


def _label(name: str, role: str) -> str:
    return f"{name} ({(role or 'specialist').replace('_', ' ')})"


def record(company_id: str, *, node: dict, agent_id, department: str, task: str,
           missing: str, session_id: str | None, founder_said: str = "") -> dict | None:
    """Open a request for this stopped work; the existing one if it is already open."""
    if not session_id or not task.strip() or not missing.strip():
        return None
    from app.repositories.department_signal_repository import DepartmentSignalRepository
    store = DepartmentSignalRepository()
    role = str(node.get("role") or "")
    task = task.strip()[:4000]
    # The same person stuck on the same task in the same chat is one question, however
    # many times the turn is retried.
    for row in store.open_requests(company_id):
        p = row.get("payload") or {}
        if (row.get("kind") == WORK_WAITING and p.get("role") == role
                and p.get("session_id") == session_id and p.get("task") == task):
            return row
    name = str(node.get("name") or role or "A teammate")
    return store.record({
        "company_id": company_id,
        "department": department or "Team",
        "kind": WORK_WAITING,
        "decision": "escalate",
        "reason": f"{_label(name, role)} stopped and is waiting on you: {missing}"[:600],
        "subject_ids": [],
        "acted_on": [],
        "payload": {"agent_id": str(agent_id or node.get("id") or ""), "role": role,
                    "name": name, "task": task, "missing": missing.strip()[:600],
                    "session_id": session_id,
                    # Their own words, kept for the run that finishes this: the task above is
                    # Alex's brief, and only the founder's words count as what the company said.
                    "founder_said": " ".join(str(founder_said or "").split())[:2000]},
    })


def _post(session_id: str, content: str, metadata: dict) -> bool:
    try:
        from app.repositories.chat_repository import ChatMessageRepository, ChatSessionRepository
        ChatMessageRepository().add(session_id, "assistant", content, metadata=metadata)
        ChatSessionRepository().touch(session_id)
        return True
    except Exception as e:
        log.warning(f"waiting work: could not post to {session_id}: {e}")
        return False


def _find_node(company_id: str, payload: dict) -> dict | None:
    from app.repositories.agent_repository import AgentRepository
    rows = AgentRepository().get_all_by_company(company_id) or []
    wanted = str(payload.get("agent_id") or "")
    return (next((a for a in rows if str(a.get("id")) == wanted), None) if wanted else None) \
        or next((a for a in rows if (a.get("role") or "") == payload.get("role")), None)


def _finish(company_id: str, request: dict, answer: str, node: dict,
            flags: dict, reply_fn, post_to: str = "") -> None:
    """The background part: the same person, the same task, now with the answer."""
    payload = request.get("payload") or {}
    session_id = str(post_to or payload.get("session_id") or "")
    name = str(node.get("name") or payload.get("name") or "Your teammate")
    role = str(node.get("role") or payload.get("role") or "")
    task = str(payload.get("task") or "")
    output, files, failed = "", [], ""
    try:
        from app.agents.registry import agent_for
        from app.agents.ceo.delegation_result import _harvest_artifacts
        agent = agent_for(company_id, node, depth=1)
        agent._chat_session_id = session_id
        # The founder's answer and the ask it completes, as the founder's own words: every
        # check of what the company may say reads the job file's request, and without one the
        # answer this run exists to use was cut out of the work as a claim nobody made.
        from app.agents.job_file import JobFile
        asked = str(payload.get("founder_said") or "").strip()
        agent._job = JobFile(answer, earlier_requests=[asked] if asked else [])
        for key, value in flags.items():
            setattr(agent, key, value)
        if reply_fn is not None:
            agent._director_reply_fn = reply_fn
            agent._director_name = "Alex"
            agent._director_role = "Chief of Staff"
        result = agent.run(
            f"{task}\n\nYOU STOPPED ON THIS EARLIER, WAITING FOR THE FOUNDER: "
            f"{payload.get('missing') or ''}\nTHE FOUNDER HAS NOW ANSWERED: {answer}\n"
            "Finish the work with it.")
        output = str(result.get("output") or "").strip()
        files = _harvest_artifacts(result)
        if getattr(agent, "_needs_founder", ""):
            failed = "still_waiting"
    except Exception as e:
        log.warning(f"waiting work {request.get('id')}: resume failed: {e}")
        failed = str(e)[:200]

    if failed and failed != "still_waiting":
        body = (f"**{name} could not finish the work you answered.** It stopped on an error "
                f"({failed[:160]}). Ask me to run it again.")
    else:
        body = f"**{name} picked this back up with your answer.**\n\n{output or '(no output)'}"
    if not failed:
        close_task(company_id, payload)
    _post(session_id, body, {
        "unprompted": True,
        "resumed_work": {"request_id": request.get("id"), "agent": name, "role": role,
                         "status": "failed" if failed and failed != "still_waiting"
                         else ("waiting" if failed else "done")},
        "actions": [{"type": "deliverable_created", "agent": name, "role": role,
                     "files": files}] if files else [],
    })
    log.info(f"waiting work {request.get('id')}: {name} resumed "
             f"({'failed' if failed else 'done'})")


#: The memory kind a founder's answer to a stopped piece of work is kept as.
FOUNDER_ANSWER = "founder_answer"


def _remember(company_id: str, payload: dict, answer: str) -> None:
    """Keep the answer as a company fact, so the next piece of work starts from it.

    Held only on the request, it closed one job and was gone: the next post about the same
    partner would stop on the same question."""
    asked = str(payload.get("missing") or "").strip()
    said = " ".join(str(answer or "").split())
    if not said:
        return
    try:
        from app.repositories.memory_repository import MemoryRepository
        MemoryRepository().save(company_id, FOUNDER_ANSWER,
                                content=(f"{asked}: {said}" if asked else said)[:1000],
                                source="founder", permanent=True)
    except Exception as e:
        log.warning(f"waiting work: the founder's answer was not kept: {e}")


def resume(company_id: str, request: dict, answer: str, *, flags: dict | None = None,
           reply_fn=None, post_to: str | None = None) -> dict:
    """Hand the stopped work back to whoever stopped, with the founder's answer.

    Returns at once - the work runs in the background and lands in the chat the founder
    answered from (`post_to`): that is the one they are looking at. Without it, the chat the
    work stopped in.
    """
    payload = request.get("payload") or {}
    if request.get("kind") != WORK_WAITING or not payload.get("task"):
        return {"resumed": False, "why": "not a piece of waiting work"}
    if not payload.get("session_id"):
        return {"resumed": False, "why": "the chat it came from is not known"}
    _remember(company_id, payload, answer)
    node = _find_node(company_id, payload)
    if not node:
        return {"resumed": False,
                "why": f"{payload.get('name') or 'that teammate'} is no longer on the team"}
    where = str(post_to or payload.get("session_id"))
    threading.Thread(target=_finish, daemon=True,
                     args=(company_id, request, answer, node, dict(flags or {}), reply_fn,
                           where)).start()
    return {"resumed": True, "agent": node.get("name") or payload.get("name"),
            "session_id": where}
