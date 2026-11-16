"""
Who do we already know at this company, and how well.

THE QUESTION THIS ANSWERS, AND WHY IT WAS UNANSWERABLE. Three separate passes have been
filing people into the graph - mail we received, mail we sent, meetings we attended - and
nothing could ask the resulting graph anything. `graph_lookup` exists and belongs to the
CEO agent; a sales agent researching fifty companies had no way to ask whether it already
knew somebody at any of them, so every lead was worked as if cold, and the strongest thing
the company owned went unused.

WHAT COUNTS AS KNOWING SOMEBODY. Not "a card exists" - that is true of every newsletter
sender that ever reached the inbox. The card has to carry evidence of contact, and the
three channels are not the same evidence:

    meeting   somebody accepted an invitation and we were in a room together
    inbound   they wrote to us - reciprocity, the first sign the relationship is not
              only in our own address book
    outbound  we wrote to them, which a cold email also satisfies

So they are weighted in that order, and the newest contact decides how much any of it
still counts: a relationship decays, and a warm path that was warm in 2023 is a cold email
with a name attached.

TWO KINDS OF DOMAIN ARE REFUSED, and only one of them is a list.

Free mail providers are named, because that is a fact about the internet rather than a
judgement: gmail.com is not an employer and no amount of evidence makes it one.

Routing relays are DERIVED, because naming them could never keep up. A notification
service mints a fresh address per message - this graph holds one person with six addresses
at replies.app.basecamp.com - so the giveaway is structural: at a real employer, one human
has one address. Where a single card holds several addresses on a domain, that domain is a
relay, and "we know someone at Basecamp" would be a falsehood the founder cannot check.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: Domains that host people rather than employ them. A list because it is a fact, not a
#: verdict - and deliberately short: every entry is a domain nobody could be "reached at
#: work" through, not merely one that looks personal.
FREEMAIL = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "outlook.com",
    "hotmail.com", "live.com", "msn.com", "icloud.com", "me.com", "aol.com",
    "proton.me", "protonmail.com", "gmx.com", "mail.com", "rediffmail.com",
    "yandex.com", "qq.com", "163.com",
})

#: Shared mailboxes, not people. Mostly RFC 2142, which standardises the first group, plus
#: the commercial ones every company runs.
#:
#: A WARM PATH IS SOMEBODY YOU CAN ADDRESS BY NAME, and that is the whole test. The live
#: run offered a real person's name beside a company's shared info@ inbox, because that
#: person happened to answer from the shared inbox that day. The founder cannot use it:
#: writing to info@ reaches whoever is on the rota, and opening with "we spoke" to a shared
#: mailbox is worse than writing cold, because it claims a relationship in front of someone
#: who has no idea what you mean.
#:
#: So the local part is checked, not the name attached to it. This is a naming convention
#: rather than a judgement - which is why it can be a list at all.
ROLE_MAILBOXES = frozenset({
    # RFC 2142
    "postmaster", "hostmaster", "webmaster", "abuse", "noc", "security", "usenet",
    "news", "uucp", "ftp", "www", "marketing", "sales", "support", "info",
    # In practice, everywhere
    "hello", "hi", "contact", "team", "admin", "office", "help", "helpdesk",
    "service", "enquiries", "enquiry", "inquiries", "careers", "jobs", "hr",
    "billing", "accounts", "accounting", "finance", "invoice", "invoices",
    "legal", "privacy", "press", "media", "partners", "orders", "bookings",
    "noreply", "no-reply", "donotreply", "do-not-reply", "notifications",
    "notification", "alerts", "mailer", "mail", "bounce", "bounces",
})

#: What one channel may contribute however often it happened. A mailing list a founder has
#: been on for years would otherwise outweigh a client they actually met, purely on volume.
_PER_CHANNEL_CAP = 8

#: Weights, strongest evidence first - see the module docstring.
_WEIGHTS = {"meeting": 3, "inbound": 2, "outbound": 1}

#: How much of the evidence still counts, by how long ago the last contact was. A cliff
#: rather than a curve: the numbers are a judgement either way, and a founder can read
#: "within the year" where they cannot read an exponent.
_RECENCY = ((90, 1.0), (365, 0.6), (1095, 0.3))
_STALE = 0.1

#: Where the labels sit. `strong` is roughly "met them, or a real exchange"; `warm` is
#: "there is a thread to point at"; anything below is a name, and is reported as one.
_STRONG, _WARM = 6.0, 2.0

#: How each channel reads back to a founder. Phrasing only - the counts decide.
_PHRASING = {
    "meeting": ("met once", "met {n}x"),
    "inbound": ("wrote to us once", "replied {n}x"),
    "outbound": ("we emailed once", "we emailed {n}x"),
}


def _domain_of(address: str) -> str:
    a = (address or "").strip().lower()
    return a.rsplit("@", 1)[-1] if "@" in a else ""


def _is_role_mailbox(address: str) -> bool:
    """Whether this address reaches a desk rather than a person - see ROLE_MAILBOXES.

    Numbered variants count: `sales2@`, `support-1@` are the same desk. A plus-tag is not
    part of the identity either, so `info+web@` is still info@.
    """
    local = (address or "").strip().lower().rsplit("@", 1)[0].split("+", 1)[0]
    return local.rstrip("0123456789-_.") in ROLE_MAILBOXES


def _days_since(stamp: str | None) -> int | None:
    if not stamp:
        return None
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except Exception:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - when).days)


def strength(card: dict) -> dict:
    """How well we know this person, with the evidence that says so.

    Returns score, label and a line a founder can check. The evidence is not decoration:
    a number nobody can audit is exactly how a warm path becomes a confident guess, and
    the entire advantage of this over a bought list is that every claim has a receipt.
    """
    attrs = (card or {}).get("attributes") or {}
    raw = 0.0
    parts: list[str] = []
    newest: int | None = None

    for channel, weight in _WEIGHTS.items():
        rec = attrs.get(channel) or {}
        count = int(rec.get("count") or 0)
        if count <= 0:
            continue
        raw += weight * min(count, _PER_CHANNEL_CAP)
        days = _days_since(rec.get("last_at"))
        if days is not None and (newest is None or days < newest):
            newest = days
        one, many = _PHRASING[channel]
        parts.append(one if count == 1 else many.format(n=count))

    factor = _STALE
    if newest is not None:
        for limit, mult in _RECENCY:
            if newest <= limit:
                factor = mult
                break

    score = round(raw * factor, 1)

    # A ONE-WAY EXCHANGE IS NOT A RELATIONSHIP, HOWEVER MUCH OF IT THERE IS.
    #
    # Caught by testing the scores rather than reasoning about them: 400 messages in and
    # nothing back scored 16.0 and read as "strong", which describes a newsletter. The
    # mirror case is worse - eight emails out and no reply is not a warm path, it is
    # somebody ignoring us, and sending a founder in on that is how this feature would
    # lose their trust the first time they used it.
    #
    # Volume was never the signal; reciprocity is. Either side answering, or a meeting
    # that somebody had to accept, is what makes it mutual - and without that the score
    # is held below `strong` no matter how large the count.
    counts = {c: int((attrs.get(c) or {}).get("count") or 0) for c in _WEIGHTS}
    mutual = counts["meeting"] > 0 or (counts["inbound"] > 0 and counts["outbound"] > 0)
    if not mutual and score >= _STRONG:
        score = _STRONG - 0.1
        parts.append("one-way so far")

    label = "strong" if score >= _STRONG else "warm" if score >= _WARM else "weak"
    if newest is not None:
        parts.append(f"last contact {newest}d ago")
    return {"score": score, "label": label,
            "evidence": ", ".join(parts) or "no contact on file"}


class WarmPath:
    """Look up the people we already know at a company."""

    def __init__(self):
        from app.repositories.graph_repository import GraphRepository
        self._graph = GraphRepository()

    def people_at(self, company_id: str, domain: str, *, limit: int = 5) -> list[dict]:
        """Everyone on file with an address at this domain, best relationship first.

        Read in Python rather than through SQL on purpose. The addresses live in a jsonb
        array, so matching a domain means a suffix test per element - which SQL can do,
        behind a generated column and an index and a migration. At this size, hundreds of
        person cards in a workspace, one filtered read of the type costs less than that
        machinery would. The day a workspace carries tens of thousands of people this
        becomes an RPC; building for that now would be building blind.
        """
        want = (domain or "").strip().lower().removeprefix("www.")
        if not want or want in FREEMAIL:
            return []

        # OURSELVES, EXCLUDED AT BOTH LEVELS - and this is not a tidiness rule.
        #
        # Asked about the founder's own domain, the first live run answered with the
        # founder: "you have a warm path into nucleoanalytics.com - rahul.mittal@". An
        # introduction to yourself is the kind of wrong answer that ends a founder's trust
        # in a feature immediately, because it proves nothing behind it knows who they are.
        #
        # `_is_staff_card` does not cover this: it asks whether a node is one of our own AI
        # employees, which is a different question from whether an address is ours. The
        # answer used here is the one the reply path maintains, the same one
        # `MemoryIngestService._is_us` reads - a second list would drift, and the drift
        # shows up as the founder's own team offered as a route to a stranger.
        ours = self._our_addresses(company_id)
        if want in self._our_domains(company_id, ours):
            return []

        try:
            rows = (self._graph._db.table("graph_entities")
                    .select("id,name,attributes")
                    .eq("company_id", company_id).eq("type", "person")
                    .limit(5000).execute().data or [])
        except Exception as e:
            log.warning(f"warm path lookup failed for {want}: {e}")
            return []

        hits: list[dict] = []
        for r in rows:
            if self._graph._is_staff_card(r):
                continue                    # our own people are not a path to a client
            attrs = r.get("attributes") or {}
            matched = [str(a) for a in (attrs.get("emails") or [])
                       if _domain_of(str(a)) == want]
            if not matched or any(a.lower() in ours for a in matched):
                continue
            # A desk is not a person - see ROLE_MAILBOXES. Dropped rather than downgraded:
            # there is no score at which "ask info@ about it" is the introduction this is
            # supposed to find.
            if all(_is_role_mailbox(a) for a in matched):
                continue
            # A relay, not an employer - see the module docstring. Refused for the whole
            # domain rather than for this card: if one person here has six addresses, the
            # domain mints them, and every other card on it is equally untrustworthy.
            if len(matched) > 1:
                log.info(f"warm path: '{want}' holds {len(matched)} addresses for one "
                         f"person - treated as a routing domain, not a company")
                return []
            hits.append({"name": r.get("name"), "email": matched[0],
                         "entity_id": r.get("id"), **strength(r)})

        hits.sort(key=lambda h: -h["score"])
        return hits[:limit]

    @staticmethod
    def _our_addresses(company_id: str) -> set[str]:
        """Every address that is ours, lowercased - or an empty set if it cannot be read.

        Empty is the safe failure here rather than the dangerous one: it costs a founder's
        own address appearing as a path, which is embarrassing, where guessing at the list
        would cost a real path being hidden, which is invisible.
        """
        try:
            from app.services.inbox.reply_identity_service import ReplyIdentityService
            return {a.lower() for a in
                    ReplyIdentityService().known_addresses(company_id, connected_only=False)}
        except Exception as e:
            log.debug(f"warm path: own-address list unavailable: {e}")
            return set()

    @staticmethod
    def _our_domains(company_id: str, ours: set[str]) -> set[str]:
        """Domains that are us, so we are never offered as a route into ourselves.

        Two sources, because neither is complete on its own. The connected mailboxes give
        the domain the founder writes from. The workspace's own website gives the domain
        the business trades under, which is often not the same one and is the one a lead
        list will turn up - research finds companies by their website, so without this a
        founder's own product could be researched, scored and handed back to them as a
        prospect they have a warm path into.

        What this cannot know is the founder's OTHER businesses: a second product on its
        own domain looks exactly like a vendor from here. That is a question only they can
        answer, and the honest handling is that the evidence line names the address, so a
        wrong one is visible rather than silent.
        """
        domains = {_domain_of(a) for a in ours} - FREEMAIL - {""}
        try:
            from app.db.client import supabase
            rows = (supabase.table("companies").select("website")
                    .eq("id", company_id).limit(1).execute().data or [])
            site = str((rows[0] if rows else {}).get("website") or "").strip().lower()
            host = site.split("://")[-1].split("/")[0].removeprefix("www.")
            if host:
                domains.add(host)
        except Exception as e:
            log.debug(f"warm path: own website unavailable: {e}")
        return domains

    def for_lead(self, company_id: str, domain: str) -> dict:
        """The warm path for one lead, shaped for an agent to put in front of a founder."""
        people = self.people_at(company_id, domain)
        if not people:
            return {"has_path": False, "domain": domain, "people": []}
        best = people[0]
        return {
            "has_path": True,
            "domain": domain,
            "strength": best["label"],
            "people": people,
            # Only what is on file, in the founder's terms.
            "summary": f"{best['name']} ({best['email']}) - {best['evidence']}",
        }
