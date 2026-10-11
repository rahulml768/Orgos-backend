"""What Sales' own outreach has led to - read back into who it goes after next.

Sales chose its next targets from the company's profile and that week's numbers, but never
from what its own emails had produced. A segment that got silence was searched again the
next day in the same words, and one that got answers was not leaned into. An employee
learns which kind of company answers; a script repeats.

This counts it, from the records: every lead Sales emailed, what kind of company it was
(the segment it was found for), what kind of address it went to (a named person or a
shared inbox the site prints), how many emails it got, and what came back - a reply and
where they stand, a meeting, a no, an opt-out, or nothing yet and for how long. Grouped by
segment and by kind of address, with the rows themselves. No model call; the director and
the researcher read it and decide.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: The note weekly._use_general_inbox writes on a lead whose address is the site's shared one.
_GENERAL_INBOX_NOTE = "general inbox"
#: A first email has had its chance once a week has passed (and the follow-up gone with it).
SETTLED_DAYS = 7
#: Settled emails a kind of company needs before its answer rate says anything about it.
ENOUGH_SETTLED = 8


def _when(value) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _outcome(lead: dict) -> str:
    reply = (lead.get("qualification") or {}).get("reply") or {}
    status = lead.get("status") or ""
    if lead.get("do_not_contact"):
        return "opted out"
    if status == "meeting":
        return "meeting booked"
    if reply.get("stance"):
        return f"replied: {reply['stance']}"
    if status == "lost":
        return "replied: not interested"
    if status == "replied":
        return "replied"
    if status == "disqualified":
        return "removed after emailing"
    if (lead.get("qualification") or {}).get("bounce"):
        # The address was dead - the company never saw the email, so this says nothing
        # about whether that kind of company answers. Counted apart from silence.
        return "bounced"
    return "no reply yet"


def outreach_record(company_id: str, now: datetime | None = None) -> dict:
    """Everyone Sales emailed and what came of it, grouped so a pattern can be seen."""
    from app.db.client import supabase as db
    from app.services.outreach.sales_delivery_service import delivery_receipts
    from app.services.outreach.sales_work import internal_test

    now = now or datetime.now(timezone.utc)
    sent: dict[str, list[dict]] = defaultdict(list)
    for r in delivery_receipts(company_id):
        lead_id = str((r.get("payload") or {}).get("lead_id") or "")
        if lead_id and r.get("status") == "sent":
            sent[lead_id].append(r)
    if not sent:
        return {"emailed": 0, "note": "Sales has not emailed anyone yet - nothing to learn from."}
    leads = {str(l["id"]): l for l in
             db.table("leads").select("*").eq("company_id", company_id)
             .in_("id", list(sent)).execute().data or []}

    rows = []
    for lead_id, sends in sent.items():
        lead = leads.get(lead_id)
        if not lead or internal_test(lead):
            continue
        first = min((_when(s.get("created_at")) for s in sends), default=None)
        detail = str(lead.get("source_detail") or "")
        rows.append({
            "company": lead.get("company_name"),
            "found_as": detail[len("lead list: "):] if detail.startswith("lead list: ")
                        else (lead.get("source") or "unknown"),
            "address": ("shared inbox from their site"
                        if _GENERAL_INBOX_NOTE in str(lead.get("notes") or "").lower()
                        else "named person" if lead.get("name") else "unrecorded"),
            "emails_sent": len(sends),
            "days_since_first": (now - first).days if first else None,
            "outcome": _outcome(lead),
            "why_now_used": (str(lead.get("notes") or "").split(". Fit:")[0][len("Why now: "):]
                             if str(lead.get("notes") or "").startswith("Why now: ") else None),
        })

    def group(key: str) -> list[dict]:
        out: dict[str, dict] = {}
        for row in rows:
            g = out.setdefault(row[key], {key: row[key], "emailed": 0, "answered": 0,
                                          "positive": 0, "no": 0, "silent": 0, "removed": 0,
                                          "bounced": 0, "settled": 0})
            g["emailed"] += 1
            if (row["days_since_first"] or 0) >= SETTLED_DAYS:
                g["settled"] += 1
            o = row["outcome"]
            if o.startswith("replied") or o in ("meeting booked", "opted out"):
                g["answered"] += 1
            if o in ("meeting booked", "replied: interested", "replied: later"):
                g["positive"] += 1
            if o in ("replied: not interested", "opted out"):
                g["no"] += 1
            if o == "no reply yet":
                g["silent"] += 1
            if o == "removed after emailing":
                g["removed"] += 1
            if o == "bounced":
                g["bounced"] += 1
        for g in out.values():
            # Whether there is enough to judge is counted, not judged: asked to decide it,
            # the director called 5 answers of 10 against 0 of 12 "not enough" every time.
            g["enough_to_judge"] = g["settled"] >= ENOUGH_SETTLED
        return sorted(out.values(), key=lambda g: -g["emailed"])

    rows.sort(key=lambda r: r["days_since_first"] if r["days_since_first"] is not None else 0)
    # An answer is something THEY did. A lead we removed ourselves answered nothing.
    answered = sum(1 for r in rows if r["outcome"].startswith("replied")
                   or r["outcome"] in ("meeting booked", "opted out"))
    return {
        "emailed": len(rows),
        "answered": answered,
        "by_kind_of_company": group("found_as"),
        "by_kind_of_address": group("address"),
        "leads": rows[:30],
        "how_to_read": (f"Counts from the records. A group's enough_to_judge is true once "
                        f"{ENOUGH_SETTLED} of its emails are at least {SETTLED_DAYS} days old; "
                        "only then does its answer rate say anything. Compare groups that "
                        "both have enough."),
    }


def outreach_lines(record: dict) -> str:
    """The record in a few plain lines, for a prompt that has no room for the rows."""
    if not record.get("emailed"):
        return record.get("note") or "Nothing emailed yet."
    lines = [f"{record['emailed']} companies emailed, {record['answered']} answered."]
    for g in record.get("by_kind_of_company") or []:
        lines.append(f"- found as '{str(g['found_as'])[:90]}': {g['emailed']} emailed, "
                     f"{g['answered']} answered ({g['positive']} positive, {g['no']} no), "
                     f"{g['silent']} silent"
                     + (f", {g['removed']} removed by us after emailing" if g["removed"] else "")
                     + (f", {g['bounced']} bounced (dead address)" if g.get("bounced") else "")
                     + ("" if g.get("enough_to_judge") else
                        f" - too early to judge ({g.get('settled', 0)} of them a week old)"))
    for g in record.get("by_kind_of_address") or []:
        lines.append(f"- sent to a {g['address']}: {g['emailed']} emailed, {g['answered']} answered"
                     + ("" if g.get("enough_to_judge") else " - too early to judge"))
    return "\n".join(lines)
