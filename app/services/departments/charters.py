"""What a department is responsible for - the part of the company it answers for.

A director given only tasks waits for the next task. A director given a responsibility can
notice that it is not being met. The charter is that responsibility, written once, read by
the director whenever they think about their department: in chat with the founder, and when
one of their department's watchers wakes them.

Principles, not procedures. What to do about a stalled pipeline is the director's call; the
charter says why a stalled pipeline is theirs to care about.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Charter:
    department: str                 # the catalog name the installed team matches
    director_role: str
    responsible_for: tuple[str, ...]
    measured_by: tuple[str, ...]
    may_do_alone: tuple[str, ...]
    needs_someone_else: tuple[str, ...]
    # Who does the two halves of following up: finding out, and writing to them.
    research_role: str = ""
    outreach_role: str = ""
    # Who counts the department's numbers each week, and who takes a booked meeting.
    analyst_role: str = ""
    closer_role: str = ""

    def text(self) -> str:
        def block(title: str, items: tuple[str, ...]) -> str:
            return title + "\n" + "\n".join(f"  - {i}" for i in items)
        return "\n".join([
            block(f"YOUR CHARTER - what {self.department} answers for:", self.responsible_for),
            block("How you can tell whether it is being met:", self.measured_by),
            block("Yours to start without asking:", self.may_do_alone),
            block("Not yours to decide - take it to Alex:", self.needs_someone_else),
        ])


SALES = Charter(
    department="Sales",
    director_role="sales_director",
    responsible_for=(
        "Turning interest into revenue: everyone who showed interest, or was found and "
        "approached, is moved toward a decision - theirs or ours.",
        "No conversation the company started is left to go cold without someone choosing "
        "to let it.",
        "A pipeline that does not run dry: companies that fit who we sell to are found and "
        "approached every week, without anyone having to ask.",
        "A pipeline that tells the truth: every stage a lead is in is a thing that happened.",
    ),
    measured_by=(
        "Open leads with no activity for longer than the company's stale limit - the "
        "target is none that nobody chose to leave.",
        "How many leads move forward a stage, and how many replies the team's follow-ups "
        "bring back.",
    ),
    may_do_alone=(
        "Research accounts, find who to talk to, and prepare follow-ups and sequences.",
        "Send lead emails and replies when the workspace enables Sales direct delivery.",
        "Start a piece of work inside Sales, or add to one already running.",
        "Decide that something is not worth the team's time now, and say why.",
    ),
    needs_someone_else=(
        "Money: discounts beyond list terms, paid tools, anything that spends.",
        "Work only another department can do, or a priority that competes with theirs.",
        "Anything that changes what the company is trying to achieve.",
    ),
    research_role="sales_development_rep",
    outreach_role="outreach_specialist",
    analyst_role="sales_analyst",
    closer_role="account_executive",
)

CHARTERS: dict[str, Charter] = {SALES.department: SALES}


def charter_for(department_name: str | None) -> Charter | None:
    """The charter an installed team works under, matched the way the catalog matches names."""
    from app.services.company.onboarding_service import match_core_department

    core = match_core_department(department_name)
    return CHARTERS.get(core) if core else None
