"""Telling the founder what a routine run made and sent, on every channel they read."""
from __future__ import annotations

from app.core.logger import get_logger
from app.services.routines.executor import RunOutcome
from app.services.routines.release import failed_item

log = get_logger(__name__)

_WORK_CHARS = 1800


def compose(routine: dict, outcome: RunOutcome, *, schedule: str, next_run: str) -> str:
    """One message: what was made, what went out, what still needs the founder, when it runs again."""
    from app.services.company.initiative_runner import file_links_markdown
    lines = [f"**Routine: {routine.get('title')}** - {schedule}"]
    if outcome.summary:
        lines.append(outcome.summary)
    work = str((outcome.team or {}).get("sections") or "").strip()
    if work:
        lines.append(work[:_WORK_CHARS] + ("\n\n... (the rest is in the files below)"
                                           if len(work) > _WORK_CHARS else ""))
    links = file_links_markdown((outcome.team or {}).get("files") or [])
    if links:
        lines.append(links)
    sent = [i for i in outcome.went_out if not failed_item(i)]
    broken = [i for i in outcome.went_out if failed_item(i)]
    if sent:
        lines.append("Went out:\n" + "\n".join(f"- {i.get('title')}" for i in sent))
    if broken:
        lines.append("Did not go out:\n" + "\n".join(
            f"- {i.get('title')}: {i.get('message') or i.get('outcome')}" for i in broken))
    if outcome.held:
        count = len(outcome.held)
        lines.append(f"{count} {'item waits' if count == 1 else 'items wait'} in Approvals for you:\n"
                     + "\n".join(f"- {i.get('title')}" for i in outcome.held))
    if outcome.needs_founder:
        lines.append(f"Needs you: {outcome.needs_founder}")
    lines.append(f"Next run: {next_run}")
    return "\n\n".join(lines)


def needs_attention(outcome: RunOutcome) -> bool:
    """Whether this run earns an email: something to decide, fix or look at."""
    return (outcome.status != "done" or bool(outcome.held) or bool(outcome.needs_founder)
            or any(failed_item(i) for i in outcome.went_out))


def deliver(company: dict, routine: dict, outcome: RunOutcome, *, schedule: str,
            next_run: str) -> dict:
    """Chat, app and connected channels every run; email only when the founder has something to do."""
    from app.services.social.digest_delivery import deliver as send, titled
    body = compose(routine, outcome, schedule=schedule, next_run=next_run)
    try:
        return send(company["id"], company, body, header="",
                    subject=titled(company, f"Routine: {routine.get('title')}"),
                    kind="routine", subject_id=str(routine.get("id")),
                    chat_title=f"Routine: {routine.get('title')}", broadcast=False,
                    chat_body=body, email=needs_attention(outcome)) or {}
    except Exception as e:
        log.warning(f"routine {routine.get('id')}: delivery failed: {e}")
        return {}
