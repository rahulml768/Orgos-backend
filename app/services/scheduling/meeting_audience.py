"""Who was in the room, and therefore who may be told about it.

The one thing that must never happen: a conversation with a client, a candidate or an
investor summarised into a channel the whole team reads. It is instant, it is visible to
everybody at once, and there is no version of "unpost" that helps.

DECIDED FROM THE ATTENDEE LIST, NOT FROM THE CONTENT. That is the whole design and it is
not caution for its own sake - it is the only signal that can be checked. A classifier
reading what was said gets "is this sensitive" right most of the time, and the times it is
wrong are invisible until the post is already up. Who was on the invite is a fact the
calendar already holds, it needs no model, and it answers a better question anyway: a
meeting with a client does not belong in #general REGARDLESS of what was discussed in it.

    everyone internal      the team already owns this - a channel is fine
    anybody external       somebody outside the company was there - the founder only
    nobody at all          a block in their own diary - there is nothing to tell anyone

WHAT "EXTERNAL" MEANS HERE is a different email domain from the company's own, taken from
the company website and the owner's own address. Not "not the owner" - that was the
existing `_external_attendees` test and it counts a colleague as an outsider, which would
mark every internal meeting private and teach everybody to ignore the distinction.

IT FAILS CLOSED, EVERY TIME. No readable domain, an attendee it cannot place, a company
with no website recorded - all of it goes to the founder rather than to a channel. The
cost of being wrong that way is one person reading something themselves. The cost the
other way does not have a ceiling.
"""

from __future__ import annotations

from urllib.parse import urlparse

from app.core.logger import get_logger

log = get_logger(__name__)

#: Domains that tell you nothing about who somebody works for. A founder on gmail and a
#: client on gmail share a domain and share no employer, so matching on it would call
#: every outsider a colleague - the exact failure this module exists to prevent.
PUBLIC_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com",
    "yahoo.com", "yahoo.co.in", "icloud.com", "me.com", "proton.me", "protonmail.com",
    "aol.com", "gmx.com", "mail.com", "zoho.com", "yandex.com", "qq.com",
})

#: What a caller does with the answer.
TEAM = "team"                 # a shared channel is fine
FOUNDER_ONLY = "founder_only"  # their own surfaces only - never a channel
NOBODY = "nobody"             # nothing worth telling anyone


def domain_of(email: str) -> str:
    part = str(email or "").strip().lower().rsplit("@", 1)
    return part[1] if len(part) == 2 and part[1] else ""


def company_domains(company: dict, owner_email: str = "") -> set[str]:
    """The domains that mean "one of us".

    Two sources because either alone is often missing: the recorded website, and the
    owner's own address. A public mailbox domain is dropped from both - a founder on
    gmail would otherwise make every gmail address in the world a colleague.
    """
    found = set()
    site = str((company or {}).get("website") or "").strip()
    if site:
        host = urlparse(site if "//" in site else f"//{site}").hostname or ""
        host = host.lower().removeprefix("www.")
        if host and host not in PUBLIC_DOMAINS:
            found.add(host)
    owner = domain_of(owner_email)
    if owner and owner not in PUBLIC_DOMAINS:
        found.add(owner)
    return found


def classify(company: dict, attendees: list, owner_email: str = "") -> dict:
    """Who may hear about this meeting. Returns {audience, why, internal, external}.

    `why` is stored and shown rather than derived later: "why did this never reach the
    channel?" has to be answerable from the decision itself, months on, without re-running
    anything.
    """
    owner = str(owner_email or "").strip().lower()
    people = []
    for a in attendees or []:
        email = str(a or "").strip().lower()
        if email and email != owner and email not in people:
            people.append(email)

    if not people:
        return {"audience": NOBODY, "why": "nobody else was on it",
                "internal": [], "external": []}

    ours = company_domains(company, owner)
    if not ours:
        # Nothing to compare against. Everyone is an unknown, so nothing is shareable.
        return {"audience": FOUNDER_ONLY,
                "why": "no company domain is recorded, so I can't tell who is internal",
                "internal": [], "external": people}

    internal = [p for p in people if domain_of(p) in ours]
    external = [p for p in people if p not in internal]
    if external:
        return {"audience": FOUNDER_ONLY,
                "why": f"{external[0]} is outside the company"
                       + (f" (and {len(external) - 1} more)" if len(external) > 1 else ""),
                "internal": internal, "external": external}
    return {"audience": TEAM, "why": "everyone on it is internal",
            "internal": internal, "external": []}


def may_broadcast(company: dict, attendees: list, owner_email: str = "") -> bool:
    """The one-line question a delivery site asks: may this reach a shared channel?"""
    return classify(company, attendees, owner_email)["audience"] == TEAM
