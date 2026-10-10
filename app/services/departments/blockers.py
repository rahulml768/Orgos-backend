"""A department that hits the same wall twice says so.

Sales' daily prospect pass ended "blocked" four days running - Oct 6, 7, 8, 9 - each time
with the same reason: no email on file for the companies it had chosen. Nothing was wrong
with any single run; each one honestly recorded what stopped it. What was missing is what
an employee does on the second day: notice it is the same wall, and go to whoever can move
it. A contact-data account, a different kind of buyer, a decision - those are the
founder's, and a team that only writes them into its own log never gets them.

So after a stuck run, the director looks at the last few runs of that job. If they stopped
on the same thing and the team cannot get past it alone, it raises ONE plain question to
Alex - a department request, the same path every other department question takes, answered
with resolve(kind=department_request) and read back by the director's next decision.
"""
from __future__ import annotations

import json

from app.core.logger import get_logger

log = get_logger(__name__)

BLOCKER = "DEPARTMENT_BLOCKER"
STUCK = frozenset({"blocked", "no_matches", "failed"})


def _run_facts(row: dict) -> dict:
    payload = row.get("payload") or {}
    prospecting = payload.get("prospecting") if isinstance(payload.get("prospecting"), dict) else {}
    play = prospecting.get("play") if isinstance(prospecting.get("play"), dict) else {}
    note = str(row.get("outcome_note") or "")
    return {
        "when": str(row.get("created_at") or "")[:16],
        "outcome": row.get("outcome") or "still running",
        "job": row.get("reason"),
        "why_it_stopped": play.get("why") or prospecting.get("error")
        or (note if note and not note.startswith(("{", "[")) else None),
        "companies_looked_at": prospecting.get("listed"),
        "chosen": [f.get("company") for f in prospecting.get("found") or [] if isinstance(f, dict)],
        "set_aside": [f"{w.get('company')}: {w.get('why')}" for w in prospecting.get("left") or []
                      if isinstance(w, dict)][:5],
    }


def raise_if_repeating(company: dict, dept: dict, charter, director: dict, kind: str,
                       *, dry_run: bool = False) -> dict | None:
    """After a stuck run of `kind`: ask the founder once if the same wall keeps stopping it.

    Returns the request it raised (or would raise, with dry_run), else None.
    """
    from app.repositories.department_signal_repository import DepartmentSignalRepository

    store = DepartmentSignalRepository()
    runs = store.recent_of_kind(company["id"], dept["name"], kind, limit=4)
    stuck = []
    for row in runs:
        if row.get("outcome") not in STUCK:
            break
        stuck.append(row)
    if len(stuck) < 2:
        return None
    # A wall is named from what the runs recorded. Asked to judge runs that recorded no
    # reason, the director named one anyway, from the job's title ("reachable coverage"
    # -> "we lack contacts") on a day the real causes were a used-up search plan, a wrong
    # segment and a dropped network. Whether a reason exists is a fact, not a judgement.
    if sum(1 for r in stuck if _run_facts(r)["why_it_stopped"]) < 2:
        log.info(f"[{dept['name']}] {len(stuck)} stuck {kind} runs, but they do not say why - "
                 "nothing to ask the founder")
        return None
    # One open question at a time: asking again before the first is answered is nagging,
    # and the answer to the first is usually the answer to the second.
    if any(r.get("department") == dept["name"] and r.get("kind") == BLOCKER
           for r in store.open_requests(company["id"])):
        return None

    name = director.get("name") or "the director"
    role = (director.get("role") or charter.director_role).replace("_", " ")
    system = (
        f"You are {name}, {role} at {company.get('name') or 'the company'}.\n\n"
        f"{charter.text()}\n\n"
        "The same job of your team has now ended without a result more than once in a row. "
        "Its runs are below, newest first, with what stopped each one. An employee who hits "
        "the same wall twice does not try a third time in silence.\n"
        "Decide:\n"
        "- same_wall: did these runs stop on the same underlying thing? Different bad luck "
        "each time is not a wall, and neither is a stop the runs do not explain: when they "
        "do not record what stopped them, naming a cause would be a guess - say false.\n"
        "- wall: that thing, in one plain sentence, from what the runs say - not a guess.\n"
        "- team_can_fix: can your team get past it on its own, with what it already has?\n"
        "- ask_founder: when it cannot, ONE question the founder can answer in a line - the "
        "decision, account or information that would move it - with the choice you would "
        "make yourself. Empty when your team can fix it.\n"
        'Return ONLY JSON: {"same_wall": true, "wall": "...", "team_can_fix": false, '
        '"ask_founder": "..."}'
    )
    context = {"job": kind, "runs": [_run_facts(r) for r in stuck],
               "what_the_company_says_about_itself": str(company.get("description") or "")[:1200]}
    try:
        from app.services.outreach.public_contacts import _ask
        decision = _ask(system, json.dumps(context, ensure_ascii=False, default=str))
    except Exception as e:
        log.warning(f"[{dept['name']}] repeat-block check failed: {e}")
        return None

    ask = str(decision.get("ask_founder") or "").strip()
    if not decision.get("same_wall") or decision.get("team_can_fix") or not ask:
        log.info(f"[{dept['name']}] {len(stuck)} stuck {kind} runs - no founder question: "
                 f"{str(decision.get('wall') or '')[:160]}")
        return None
    request = {"company_id": company["id"], "department": dept["name"], "kind": BLOCKER,
               "decision": "escalate", "reason": ask[:600], "subject_ids": [], "acted_on": [],
               "payload": {"job": kind, "wall": str(decision.get("wall") or "")[:400],
                           "runs": [_run_facts(r) for r in stuck]}}
    if dry_run:
        return request
    saved = store.record(request)
    log.info(f"[{dept['name']}] raised a blocker to Alex after {len(stuck)} stuck {kind} runs")
    return saved
