"""What a week's mission is for Sales - the parts mission.py leaves to the department.

Sales already has standing work that runs without anyone asking: the pipeline is refilled,
contacts are looked up, first emails go out, quiet leads are followed up, replies are
answered, meetings are prepared for. None of that is a week's mission - it happens whether
or not the director plans anything. What the director plans is what nobody is doing: the
work that makes the standing work land better, given to the person whose remit it is.

So the four things said here are Sales' own:

    standing what already runs, by name - built from what this workspace actually has on,
             because with direct delivery off the daily refill and the contact retries do
             not run, and telling the director they do would leave that work to nobody
    ground   what is left for the week
    waits    what a piece of Sales work can be waiting on: nothing, a lead who has answered,
             or a decision that is someone else's
    on file  the pipeline itself, quoted with every part - the rows are what the team is
             asked to learn from, and not every role has a tool that reads them
"""
from __future__ import annotations

from datetime import datetime

from app.services.departments import mission
from app.services.departments.watchers import last_activity
from app.services.outreach.sales_work import business_leads, work_state

WAITS_ON = ("nothing", "a_conversation", "an_open_decision")
#: The stages a lead is in once they have answered - when there is somebody to prepare for.
ANSWERED = ("replied", "meeting", "proposal")


def in_conversation(numbers: dict) -> bool:
    """Has any open lead answered? Counted from the pipeline, never judged."""
    at_stage = (numbers or {}).get("at_stage") or {}
    return any(int(at_stage.get(stage) or 0) > 0 for stage in ANSWERED)


def _jobs(delivery_on: bool, stale_after_days: float) -> list[tuple[str, str, str]]:
    """(name, what it does, the charter role that does it), as this workspace has it."""
    if delivery_on:
        jobs = [
            ("finding_companies", "the search you ask for in `prospect` is run right after "
                                  "this review, and on any other day the pipeline runs "
                                  "short of leads that can be written to - companies that "
                                  "fit who we sell to, up to the week's limit",
             "research_role"),
            ("contact_lookup", "for an account with no address, who to write to is looked "
                               "up, and looked up again on the day it was booked for (each "
                               "line of the pipeline below says when) - the same public "
                               "lookup, retried", "research_role"),
            ("first_emails", "the accounts chosen get a first email, sent under the "
                             "workspace's delivery policy", "outreach_role")]
    else:
        jobs = [
            ("finding_companies", "the search you ask for in `prospect` is run right after "
                                  "this review, up to the week's limit", "research_role"),
            ("contact_lookup", "for the accounts chosen from that search, who to write to "
                               "is looked up", "research_role"),
            ("first_emails", "the accounts chosen get a first email drafted, and it waits "
                             "for the founder's yes", "outreach_role")]
    return jobs + [
        ("follow_ups", f"a lead quiet for {stale_after_days:g}+ days is brought to you and "
                       "followed up", "outreach_role"),
        ("replies", "a lead who answers is answered, and offered a meeting from the real "
                    "calendar", "outreach_role"),
        ("meetings", "a booked meeting gets its call prep the day before and a proposal "
                     "draft after", "closer_role"),
        ("monday_count", "the pipeline is counted every Monday - stages, what moved, which "
                         "emails were answered, and a forecast from the company's own "
                         "history", "analyst_role")]


def standing_work(delivery_on: bool, stale_after_days: float = 5, charter=None,
                  team: list[dict] | None = None) -> list[tuple[str, str]]:
    """The work that runs without the director, each job with whose it is.

    Whose, because the job's name alone did not stop it being handed out. With the search
    for new companies already in `prospect`, the director gave the researcher "build a lead
    list of 3 new B2B SaaS companies" as his week and said none of the standing work did it
    - the same search, run twice, with the founder told it was the week's work.
    """
    names = {t["role"]: t["name"] for t in team or []}
    out = []
    for name, means, attr in _jobs(delivery_on, stale_after_days):
        role = getattr(charter, attr, "") if charter else ""
        who = names.get(role)
        out.append((name, (f"{who}'s, without being asked - " if who else "") + means))
    return out


def with_standing(team: list[dict], charter, delivery_on: bool) -> list[dict]:
    """Each teammate as the director is shown them, with the standing work already theirs.

    Put on the person because the director plans one person at a time: going through the
    researcher, what he already does every day is the thing to see beside his remit.
    """
    theirs: dict[str, list[str]] = {}
    for name, _, attr in _jobs(delivery_on, 5):
        theirs.setdefault(getattr(charter, attr, ""), []).append(name)
    return [{**t, "standing_work_already_theirs": theirs[t["role"]]} if theirs.get(t["role"])
            else t for t in team]


def validated(raw: dict, team: list[dict], days: list[str], max_items: int,
              numbers: dict, standing: list[tuple[str, str]] | None = None) -> dict:
    """Sales' week, held to the team and to what can be used (see mission.validated_week).

    Work that prepares for a lead who has answered goes ahead when one has, and is held
    when none has: a discovery guide for a meeting nobody has booked is the same pile a
    post for a channel nobody connected is.
    """
    return mission.validated_week(raw, team, days, max_items, options=WAITS_ON, holds={
        "an_open_decision": "a decision that is not Sales'",
        **({} if in_conversation(numbers) else {"a_conversation": "a lead who has answered"})},
        standing=tuple(name for name, _ in (standing or standing_work(True))))


def brief(max_items: int, standing: list[tuple[str, str]] | None = None) -> str:
    return mission.week_brief(
        standing=standing or standing_work(True),
        ground=(
            "Each person's entry below lists the standing work that is already theirs. "
            "Their day this week is something that work does not do - not more of it, and "
            "not the same thing for different leads. Under your pipeline is what the standing "
            "work kept running into. Before you give anyone \"nothing\", ask whether one of "
            "those falls in their remit: the standing work cannot answer them, and a week in "
            "which nobody does is a week the pipeline stands still. "
            "Everything that reaches a lead is done by the standing work, under the "
            "workspace's Sales delivery policy and its limits - an item this week writes to "
            "nobody. WHAT IS LEFT FOR THE WEEK is what makes "
            "that standing work land better. It is work to KNOW or to PREPARE: it needs only "
            "what is already on file - the pipeline's own rows, what was sent and what came "
            "back, what the company says about itself, anything public - and a reader: you, "
            "the founder, a teammate. It is used the day it is read. Judge each remit "
            "against the numbers and the pipeline below, not against what a sales team does "
            "in general. An item says what, about which accounts "
            "or which emails, and which question it answers - enough that the person given "
            "it could start without asking you anything. Its done_when says what the reader "
            "will know, or be able to decide, that they cannot today. "),
        worth=(
            "The work worth a day is work that moves one of your numbers above, or makes a "
            "decision that is already waiting easier to take - for the founder, for "
            "Marketing, for you. Where the numbers say there is too little to learn from, "
            "that is the finding: an analysis of a handful of rows is noise, and the work "
            "worth doing is whatever would make the handful bigger or the next ones better. "
            "What is waiting on someone else stops the work that depends on it, not the "
            "rest.\n"),
        waits=[
            ("nothing", "once it exists, somebody (you, the founder, a teammate) can read it "
                        "and act on it this week as things stand"),
            ("a_conversation", "it prepares for a lead who has answered - a reply, a meeting, "
                               "a deal - and is of use only once one has"),
            ("an_open_decision", "it is only of use after something already asked for and "
                                 "not yet answered: a question with Alex, an email waiting "
                                 "for the founder's yes")],
        also=(
            "New companies to look for go in `prospect` and nowhere else: that search is run "
            "from there, up to the week's limit. Giving the same search to somebody as work "
            "as well gets it run twice.\n"),
        never=("Nothing in the week writes to a lead, books anyone or spends: that is the "
               "standing work's, under the workspace's delivery policy."),
        max_items=max_items)


def fields(standing: list[tuple[str, str]] | None = None) -> str:
    return mission.week_fields(WAITS_ON, tuple(name for name, _ in (standing or standing_work(True))))


def _in_hand(lead: dict) -> str:
    """What the standing work has recorded against a lead, in a clause."""
    work = work_state(lead)
    if not work.get("state"):
        return ""
    return (" | standing work has it with " + str(work.get("owner") or "Sales").replace("_", " ")
            + f" - {str(work['state']).replace('_', ' ')}"
            + (f": {' '.join(str(work['reason']).split())[:200]}" if work.get("reason") else "")
            + (f" (looks again {str(work['next_review_at'])[:10]})"
               if work.get("next_review_at") else ""))


def pipeline_on_file(leads: list[dict], now: datetime, budget: int = 7000) -> str:
    """The pipeline as it stands, for whoever is given work on it.

    The week's work is to learn from these rows, and they go with the work for the reason
    Marketing's drafts do: asked to refine drafts nobody on the team could read, three
    specialists said so and the director then invented five briefs. Closed leads are
    included with the reason on their last step - why a lead was dropped is the part most
    worth reading. What does not fit is counted, not silently left out.

    Each line also says what the standing work has in hand for that lead: whose move it is,
    why, and when it looks again. Without it the director gave "find contacts for the nine
    accounts with no address" to her researcher as the week's work and called it something
    nobody was doing - the lookup had run the day before, found nothing public, and was
    booked to run again the next morning.
    """
    lines, used, left_out = [], 0, 0
    rows = sorted(business_leads(leads or []),
                  key=lambda l: last_activity(l) or now, reverse=True)
    for lead in rows:
        trail = [e for e in (lead.get("pipeline") or []) if isinstance(e, dict)]
        last = trail[-1] if trail else {}
        seen = last_activity(lead)
        quiet = int((now - seen).total_seconds() / 86400) if seen else 0
        note = " ".join(str(last.get("note") or lead.get("notes") or "").split())[:220]
        line = (f"[{len(lines) + 1}] {lead.get('company_name') or lead.get('target_domain') or 'unnamed'}"
                + (f" ({lead['target_domain']})" if lead.get("target_domain") else "")
                + f" - {lead.get('status') or 'new'}, quiet {quiet} day(s), "
                + (f"address on file ({lead.get('contact_title') or 'no title'})"
                   if lead.get("email") else "no address on file")
                + (f", last step by {str(last['by']).replace('_', ' ')}" if last.get("by") else "")
                + (f": {note}" if note else "")
                + _in_hand(lead))
        if used + len(line) > budget:
            left_out += 1
            continue
        lines.append(line)
        used += len(line)
    if not lines:
        return ""
    met = open_questions(leads, now)
    return ("THE PIPELINE AS IT STANDS - the department's own rows, quoted here so the work "
            "is done from what is on file and not from memory"
            + (f" ({left_out} more exist and did not fit)" if left_out else "") + ":\n"
            + "\n".join(lines)
            + ("\n\nWHAT THE STANDING WORK KEPT RUNNING INTO - counted from the rows above. It "
               "will meet each of these again the same way, and cannot answer any of them for "
               "itself:\n" + "\n".join(f"- {q}" for q in met) if met else ""))


#: What a lead's standing work recorded when it could not go on, as the question it leaves.
_STUCK = (
    ("contact_missing", "Who to write to was looked up at {n} account(s) and nothing usable "
                        "was found"),
    ("outreach_blocked", "{n} first email(s) were chosen and never sent"),
    ("fit_deferred", "{n} account(s) the search found were set aside as a poor or "
                     "unconfirmed fit"),
)


def open_questions(leads: list[dict], now: datetime) -> list[str]:
    """What the standing work kept running into, as facts. Pure: rows in, lines out.

    A director who reads each teammate against their standing work finds every one of them
    idle: nobody quiet to follow up, no meeting to prepare, the count already done. Measured
    on the real pipeline - nine accounts with no address, three first emails never sent,
    nothing answered - she took no mission, 3 runs of 3, and the team had a week off while
    the pipeline stood still. The standing work meets these every time and does the same
    thing again; what it keeps meeting is what the week is for. Said here as counts, the
    accounts and the reasons recorded against them - never as a suggested answer.
    """
    rows = [l for l in business_leads(leads or []) if not l.get("do_not_contact")]
    out = []
    for state, said in _STUCK:
        hit = [l for l in rows if work_state(l).get("state") == state]
        if not hit:
            continue
        names = ", ".join(str(l.get("company_name") or l.get("target_domain") or "?")
                          for l in hit[:10])
        why = list(dict.fromkeys(" ".join(str(work_state(l).get("reason") or "").split())[:160]
                                 .rstrip(". ") for l in hit if work_state(l).get("reason")))
        out.append(said.format(n=len(hit)) + f": {names}."
                   + (" Recorded: " + " | ".join(why[:3]) + "." if why else ""))
    waiting = [l for l in rows if l.get("status") == "contacted"]
    if waiting:
        out.append(f"{len(waiting)} contacted and not answered: "
                   + ", ".join(str(l.get("company_name") or "?") for l in waiting[:10]) + ".")
    return out
