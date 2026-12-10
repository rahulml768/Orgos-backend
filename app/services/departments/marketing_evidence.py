"""Deterministic evidence in the existing briefing, outside LLM summarisation."""
from urllib.parse import urlencode


def file_links(company_id: str, artifacts: list, frontend_url: str) -> list[dict]:
    from app.services.content.deliverable_files import resolve, DeliverableAccessError
    out, seen = [], set()
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        report_id = str(artifact.get('report_id') or artifact.get('page_id') or '')
        # A step's files arrive flat, each carrying its own report_id; a report arrives with its files inside.
        nested = artifact.get('files')
        for file in nested if isinstance(nested, list) else [artifact]:
            if not isinstance(file, dict):
                continue
            name = str(file.get('name') or '')
            try:
                resolve(company_id, report_id, name)
            except (DeliverableAccessError, OSError, ValueError):
                continue
            if (report_id, name) in seen:
                continue
            seen.add((report_id, name))
            kind = str(file.get('format') or name.rsplit('.', 1)[-1]).upper()
            out.append({'name': name, 'label': f"{file.get('title') or name} ({kind})",
                        'url': frontend_url.rstrip('/') + '/deliverable?' +
                        urlencode({'report': report_id, 'name': name})})
    return out[:8]


def summary(record: dict) -> str:
    prepared, blocked, asks = [], [], []
    for mission in record.get('missions') or []:
        for step in mission.get('steps') or []:
            if str(step.get('owner') or '').lower() != 'marketing':
                continue
            title = step.get('title') or 'Marketing work'
            returned = step.get('returned') or {}
            if step.get('status') == 'blocked':
                reason = step.get('stuck_because') or 'The saved step has no recorded reason.'
                blocked.append(f'- {title}: {reason}')
            elif (step.get('status') == 'done' and str(returned.get('when') or '').startswith(('today', 'yesterday'))):
                links = returned.get('file_links') or []
                details = '; '.join(f'[{(link.get("label") or link["name"]).replace("[", "").replace("]", "")}]({link["url"]})' for link in links)
                where = (f' — {details}' if details else f' — [read it in the chat]({returned["chat_url"]})'
                         if returned.get('chat_url') else ' — completed step recorded; no verified file link available.')
                prepared.append(f'- {title}' + where)
            if returned.get('needs_founder') and (step.get('status') != 'done' or returned.get('approvals')):
                asks.append(f'- {title}: {returned["needs_founder"]}')
            for approval in returned.get('approvals') or []:
                asks.append(f'- Review approval: {approval}')
    for question in (record.get('waiting_on_founder') or {}).get('department_questions') or []:
        if str(question.get('department') or '').lower() == 'marketing' and question.get('asks'):
            asks.append(f'- {question["asks"]}')
    sections = []
    for heading, items in (('Marketing — prepared work', prepared), ('Marketing — blocked', blocked),
                           ('Marketing — needs your decision', asks)):
        if items:
            sections.append(f'*{heading}*\n' + '\n'.join(list(dict.fromkeys(items))[:8]))
    return '\n\n'.join(sections)


def has_work(record: dict) -> bool:
    # An unanswered question alone must not turn into a daily nag.
    return any(str(step.get('owner') or '').lower() == 'marketing' and (
        step.get('status') == 'blocked' or (step.get('status') == 'done' and
        str((step.get('returned') or {}).get('when') or '').startswith(('today', 'yesterday'))))
        for mission in record.get('missions') or [] for step in mission.get('steps') or [])
