"""
Conversations where somebody is waiting on us.

The inbox pipeline handles one message at a time - triage it, draft a reply, show it - and
then lets go. Nothing looks at what happened next. So a client who wrote "any update on any
of these items? just want to check in" is, eight days later, in exactly the same position,
and nothing in the product knows.

This is the cheapest useful signal the mailbox has and it needs no model: a thread whose most
recent message came from THEM, with no reply recorded from us, is a thread someone is waiting
on. Ordered by how long they have waited.

WHAT MAKES IT USABLE IS WHO IT IGNORES. Run over the raw mailbox it returns 74 threads, of
which most are an invoice, a breach notice and a marketing blast - none of them owed a reply.
The filter is the contact cards: a card exists only for someone whose message a person
actually wrote, so requiring a known contact reuses that judgement instead of making a second
one that would drift from it.

ONE HONEST LIMIT: it can only see replies that went out THROUGH US. A founder who answered
from the Gmail app leaves no trace here, so this reports what we have no record of answering,
never that nothing was answered - and the wording it hands Alex says exactly that.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)


class AwaitingReplyService:

    def __init__(self):
        from app.db.client import supabase
        self._db = supabase

    def waiting(self, company_id: str, *, min_days: int = 2, limit: int = 12) -> list[dict]:
        """Threads a known contact is waiting on, longest wait first."""
        contacts = self._contacts(company_id)
        if not contacts:
            return []

        columns = ("thread_id,from_name,subject,received_at,sent_at,reply_to,"
                   "original_from,original_to,attention,is_correspondence,"
                   "draft_status,draft_unknowns")
        rows = None
        # With the category (migration 123) first; without it, as before, so a database
        # that has not run it keeps its list rather than losing it.
        for select in (columns + ",source,mail_category", columns):
            try:
                rows = (self._db.table("inbound_emails").select(select)
                        .eq("company_id", company_id).neq("attention", "drop")
                        .order("received_at", desc=True).limit(600).execute().data or [])
                break
            except Exception as e:
                log.debug(f"awaiting-reply: read with [{select[-30:]}] failed: {e}")
        if rows is None:
            log.warning("awaiting-reply: could not read mail")
            return []

        now = datetime.now(timezone.utc)
        newest: dict[str, dict] = {}
        answered: set[str] = set()
        for r in rows:
            tid = str(r.get("thread_id") or "")
            if not tid:
                continue
            # Rows arrive newest-first, so the first sighting of a thread is its latest
            # message; every row is still scanned, because a reply sent on an EARLIER message
            # settles the whole thread and would be missed by looking only at the newest.
            newest.setdefault(tid, r)
            if r.get("sent_at"):
                answered.add(tid)

        out = []
        for tid, msg in newest.items():
            if tid in answered:
                continue
            # THE OWNER SPOKE LAST. The sent folder is synced now (source "sent"), so a reply
            # written in the Gmail app is visible - and when it is the newest message in the
            # thread, nobody is waiting on us. Measured: a client thread the founder answered
            # from Gmail on the 25th stayed on this list, and on the dashboard, as "waiting".
            if (msg.get("source") or "") == "sent":
                continue
            # The verdict recorded for THIS message, not for its sender. Required to be
            # explicitly true: null means the ingest has not read it yet, and treating
            # unknown as correspondence is how an unread backlog arrives as false alarms.
            if msg.get("is_correspondence") is not True:
                continue
            # WHAT THE MESSAGE IS, decided once by MailClassifier. A job alert, a
            # fundraising appeal or "new post on the SkyDeck page" can read like
            # correspondence and come from someone with a card; only a person writing to
            # the owner is waiting on them. Unclassified mailbox mail waits for its
            # verdict rather than showing up as a false alarm.
            if "mail_category" in msg and (msg.get("source") or "") == "inbox":
                from app.services.inbox.mail_work_gate import PERSON
                if msg.get("mail_category") not in PERSON:
                    continue
            who = (msg.get("reply_to") or msg.get("original_from") or "").strip().lower()
            if who not in contacts:
                continue
            try:
                when = datetime.fromisoformat(
                    str(msg.get("received_at")).replace("Z", "+00:00"))
            except Exception:
                continue
            days = (now - when).days
            if days < min_days:
                continue
            out.append({
                "thread_id": tid,
                "who": contacts[who],
                "address": who,
                "subject": (msg.get("subject") or "").strip(),
                "days_waiting": days,
                "last_message_at": msg.get("received_at"),
                # WHICH OF OUR ADDRESSES they wrote to. Carried because anything that
                # answers them has to answer FROM it: a reply from a mailbox the person
                # never wrote to reads as a stranger joining in, which is the whole
                # reason ReplyIdentityService exists on the drafted-reply path.
                "wrote_to": (msg.get("original_to") or "").strip().lower(),
                # WHY THIS ONE IS STILL SITTING THERE. Alex tried, found she could only
                # write "I'm checking on that", and held it rather than sending the founder
                # an approval for a sentence that answers nothing. Carrying the gap here is
                # what turns a stalled thread into a request the founder can act on: they
                # know the one fact that is missing, and nobody else does.
                "needs_you": msg.get("draft_status") == "needs_you",
                "missing": (msg.get("draft_unknowns") or "").strip() or None,
            })

        out.sort(key=lambda r: -r["days_waiting"])
        return out[:limit]

    def with_context(self, company_id: str, *, min_days: int = 2,
                     limit: int = 12) -> list[dict]:
        """The same list, each entry carrying what we know about the person.

        The wait is the reason to look; the context is what lets the founder act without
        opening anything. A row saying "Adam Giriunas - 3 days" sends them to the mailbox to
        find out who Adam is, which is the work this was supposed to remove - so the card
        that was built from his own emails travels with it.
        """
        rows = self.waiting(company_id, min_days=min_days, limit=limit)
        if not rows:
            return []

        try:
            from app.repositories.commitment_repository import CommitmentRepository
            open_all = CommitmentRepository().get_open(company_id, limit=200) or []
        except Exception as e:
            log.debug(f"awaiting-reply: commitments unavailable: {e}")
            open_all = []

        # ONE READ FOR EVERYONE, not five per person. This ran person_by_email, get_by_id,
        # edges out, edges in and the linked names for each row - sixty round trips for a
        # dozen people - and the dashboard waited on all of them for one status line.
        # The cards are the ones `waiting` already loaded; the links come in two queries.
        cards = {r["address"]: self._card(company_id, r["address"]) for r in rows}
        links = self._links(company_id, [c["id"] for c in cards.values() if c])
        for r in rows:
            r["works_on"] = []
            r["open_promises"] = [
                str(c.get("description") or "")[:120] for c in open_all
                if str(c.get("thread_id") or "") == r["thread_id"]][:4]
            card = cards.get(r["address"])
            if not card:
                continue
            r["emails"] = [str(e) for e in ((card.get("attributes") or {}).get("emails") or [])]
            seen: set = set()
            for e in links["edges"].get(card["id"], []):
                dst = links["names"].get(e["dst_id"])
                # One line per thing they are connected to: four spellings of "wrote to
                # Rachel" is one fact, and a card that spends its space on that has no
                # room left for the project they are actually working on.
                if dst and dst not in seen:
                    seen.add(dst)
                    r["works_on"].append(
                        {"relation": e["relation"].replace("_", " "), "what": dst})
                if len(r["works_on"]) >= 6:
                    break
        return rows

    def _contacts(self, company_id: str) -> dict[str, str]:
        """address -> name, for people the company actually corresponds with.

        Built from the graph rather than from the mailbox: a person card is only opened for
        a message a human wrote, so this inherits that filter for free.
        """
        return {addr: (card.get("name") or "").strip()
                for addr, card in self._cards(company_id).items()}

    def _cards(self, company_id: str) -> dict[str, dict]:
        """address -> person card, read once per instance (waiting and its context share it)."""
        cached = getattr(self, "_cards_by_address", None)
        if cached is not None and cached[0] == company_id:
            return cached[1]
        try:
            rows = (self._db.table("graph_entities").select("id,name,attributes")
                    .eq("company_id", company_id).eq("type", "person")
                    .limit(300).execute().data or [])
        except Exception as e:
            log.warning(f"awaiting-reply: could not read contacts: {e}")
            return {}
        out: dict[str, dict] = {}
        for r in rows:
            for a in ((r.get("attributes") or {}).get("emails") or []):
                addr = str(a).strip().lower()
                if addr:
                    out[addr] = r
        self._cards_by_address = (company_id, out)
        return out

    def _card(self, company_id: str, address: str) -> dict | None:
        return self._cards(company_id).get((address or "").strip().lower())

    def _links(self, company_id: str, card_ids: list[str]) -> dict:
        """Every card's links in both directions, and the names at their ends, in three reads.

        {"edges": {card_id: [edge, ...]}, "names": {entity_id: name}} - the same edges the
        one-card-at-a-time `neighbors(depth=1)` returned, outgoing first, up to 40 each way.
        """
        ids = sorted({i for i in card_ids if i})
        if not ids:
            return {"edges": {}, "names": {}}
        cap = 40 * len(ids)
        try:
            out = (self._db.table("graph_edges").select("src_id, relation, dst_id")
                   .eq("company_id", company_id).in_("src_id", ids).limit(cap).execute().data or [])
            inc = (self._db.table("graph_edges").select("src_id, relation, dst_id")
                   .eq("company_id", company_id).in_("dst_id", ids).limit(cap).execute().data or [])
        except Exception as e:
            log.debug(f"awaiting-reply: links unavailable: {e}")
            return {"edges": {}, "names": {}}
        edges: dict[str, list] = {}
        for e in out:
            edges.setdefault(e["src_id"], []).append(e)
        for e in inc:
            edges.setdefault(e["dst_id"], []).append(e)
        ends = sorted({e["dst_id"] for e in out + inc} | set(ids))
        names: dict[str, str] = {}
        try:
            for i in range(0, len(ends), 150):
                for r in (self._db.table("graph_entities").select("id,name")
                          .in_("id", ends[i:i + 150]).execute().data or []):
                    names[r["id"]] = r.get("name") or ""
        except Exception as e:
            log.debug(f"awaiting-reply: linked names unavailable: {e}")
        return {"edges": {k: v[:80] for k, v in edges.items()}, "names": names}
