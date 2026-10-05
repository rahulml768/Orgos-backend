"""Put a Sales work result in Alex's app chat, once per durable signal."""
from uuid import NAMESPACE_URL, uuid5

from app.services.departments.outcomes import outreach_sent
from app.services.outreach.sales_work import work_state


def backlog_text(director: dict, result: dict, leads: list[dict], names: dict | None = None) -> str:
    selected = set(result.get("approached") or [])
    play = result.get("play") or {}
    sent = sum(outreach_sent(row) for row in play.get("approvals") or [])
    sent_label = "not reconciled" if result.get("error") else str(sent)
    lines = ["Sales update from Alex",
             (f"{director.get('name') or 'Sales director'}'s team searched for new buyer accounts. "
              f"New accounts saved: {result.get('new', 0)}." if result.get("discovery") else
              f"{director.get('name') or 'Sales director'} reviewed the saved prospect backlog."),
             f"Accounts selected: {len(selected)}. Confirmed emails sent in this pass: {sent_label}."]
    for lead in leads:
        if str(lead["id"]) not in selected:
            continue
        work = work_state(lead)
        owner = (names or {}).get(work.get("owner")) or str(work.get("owner") or "Sales").replace("_", " ")
        lines.append(f"- {lead.get('company_name') or lead['id']}: "
                     f"{work.get('state') or 'awaiting delivery evidence'}; "
                     f"next move: {owner}. "
                     f"{work.get('reason') or ''}"
                     + (f" Next review: {work['next_review_at']}." if work.get('next_review_at') else ""))
    for wait in result.get("left") or []:
        lines.append(f"- {wait.get('company') or wait.get('id')}: deferred. {wait.get('why') or ''}")
    if result.get("error"):
        lines.append(f"Work failed: {result['error']}")
    elif play.get("status") in ("blocked", "failed"):
        lines.append(f"Delivery status: {play['status']}. {play.get('why') or 'See the saved lead blockers.'}")
    lines.append("You can reply here to Alex about the next step.")
    return "\n".join(lines)


def publish_backlog(company: dict, dept: dict, director: dict, signal_id: str,
                    result: dict) -> dict:
    from app.repositories.chat_repository import ChatMessageRepository, ChatSessionRepository
    from app.repositories.lead_repository import LeadRepository
    from app.repositories.agent_repository import AgentRepository

    messages, sessions = ChatMessageRepository(), ChatSessionRepository()
    message_id = str(uuid5(NAMESPACE_URL, f"sales-backlog:{company['id']}:{signal_id}"))
    existing = messages.get_by_id(message_id)
    if existing:
        return {"session_id": existing["session_id"], "message_id": message_id}
    ref = f"department_report:{dept['id']}"
    session = sessions.find_by_external_ref(company["id"], ref)
    if not session:
        session = sessions.create_session(company["id"], title=f"{dept['name']} - updates",
                                          external_ref=ref)
    rows = LeadRepository().list_for_company(company["id"], limit=2000)
    names = {a.get("role"): a.get("name")
             for a in AgentRepository().get_by_department(dept["id"]) or []}
    record = {"id": message_id, "session_id": session["id"], "role": "assistant",
              "content": backlog_text(director, result, rows, names),
              "metadata": {"proactive": True, "unprompted": True, "reporter": "Alex",
                           "department": dept["name"], "department_signal_id": signal_id,
                           "source": "sales_backlog"}}
    try:
        saved = messages.create(record)
    except Exception:
        # Two workers may finish together. The primary key makes posting idempotent.
        saved = messages.get_by_id(message_id)
        if not saved:
            raise
    sessions.touch(saved["session_id"])
    return {"session_id": saved["session_id"], "message_id": saved["id"]}
