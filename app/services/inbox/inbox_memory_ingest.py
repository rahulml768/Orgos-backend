"""
Read the inbox into memory - one card per person, filed by address.

Mail was already being triaged, drafted and reported on, all of it one message at a time.
Nothing accumulated: the fifteenth message from a client arrived with no more context than
the first, and a founder asking "what's the story with Rachel" got whatever a search turned
up rather than what the company knows about her.

This walks the messages that have not been read into the graph yet and hands each one to
`MemoryIngestService.ingest_email`, which files it under the person who sent it.

WHY THE ADDRESS AND NOT THE NAME. Resolution everywhere else in the graph is by meaning -
right for a company or a deliverable, and wrong for a human being. "Reese" is our SEO
specialist, and "reese" is also our interview specialist, and one day it is somebody at a
client; an exact name match would pour one person's history into another's, and Alex would
repeat it confidently to the wrong face. An address identifies exactly one person, so that
is the key. A person having several addresses is normal and expected, which is why a card
holds a list - and two cards for one human is merely incomplete, which Alex says out loud,
where one card for two humans is wrong in a way nobody would catch by reading the graph.

MARKED ONLY ON SUCCESS. `memory_ingested_at` is set after the ingest returns, so a message
that failed mid-way is picked up by the next run instead of being silently skipped forever.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

# Long enough to hold a real message, short enough that a newsletter's footer does not
# dominate the extraction. Measured against the connected mailbox: real client mail carries
# its ask well inside this.
_MAX_BODY = 4000


class InboxMemoryIngest:

    def __init__(self):
        from app.db.client import supabase
        from app.repositories.graph_repository import GraphRepository
        from app.services.memory.memory_ingest_service import MemoryIngestService
        self._db = supabase
        self._graph = GraphRepository()
        self._memory = MemoryIngestService()
        #: domain -> whether display names on it name people. Held for the run: the answer
        #: cannot change mid-pass, and a routing domain appears on most rows in a batch.
        self._route_names: dict[str, bool] = {}

    def sweep(self, *, limit: int = 15) -> dict:
        """Read newly-arrived mail for every workspace. Called from the background loop.

        RUNS AFTER THE FILTER AND THE JUDGE, never before: `attention` is what tells this
        which messages are correspondence at all, and a message not yet judged has no
        verdict to read. Ordering it earlier would not fail loudly - it would quietly ingest
        whatever happened to be judged already, which is the newest handful.

        The per-pass limit is small on purpose. Each message costs an LLM call, and this
        shares a daily budget with the work a founder is actually waiting on; a backlog
        drains over several passes rather than spending the day's tokens in one.
        """
        totals = {"read": 0, "skipped": 0, "cards": 0}
        try:
            rows = (self._db.table("gmail_sync_state").select("company_id")
                    .eq("enabled", True).execute().data or [])
        except Exception as e:
            log.warning(f"inbox memory sweep: could not list workspaces: {e}")
            return totals
        for cid in {str(r.get("company_id")) for r in rows if r.get("company_id")}:
            try:
                r = self.run(cid, limit=limit)
                for k in totals:
                    totals[k] += r.get(k, 0)
            except Exception as e:
                log.warning(f"inbox memory sweep failed for {cid}: {e}")
        return totals

    def run(self, company_id: str, *, limit: int = 50) -> dict:
        """Read up to `limit` unprocessed messages into the graph."""
        rows = self._pending(company_id, limit)
        if not rows:
            return {"read": 0, "skipped": 0, "cards": 0}

        read = skipped = cards = 0
        threads_seen: set[str] = set()
        for row in rows:
            # OUR OWN OUTBOUND MAIL TAKES THE CHEAP PATH - see _note_outbound.
            if (row.get("source") or "") == "sent":
                if self._note_outbound(company_id, row):
                    read += 1
                    cards += 1
                else:
                    skipped += 1
                self._mark(row["id"])
                continue
            # WHO TO FILE IT UNDER: Reply-To first. On the connected mailbox the client's
            # own mail arrives From a tool's notification address and carries the human in
            # Reply-To, so preferring From would file fifteen different people under one
            # robot. Falls back to From when no Reply-To was declared.
            sender = (row.get("reply_to") or row.get("original_from") or "").strip().lower()
            text = self._text(row)
            if not sender or len(text) < 40:
                skipped += 1
                self._mark(row["id"])
                continue
            name = (row.get("from_name") or "").strip()
            thread = str(row.get("thread_id") or "").strip()
            try:
                counts = self._memory.ingest_email(
                    company_id, text, sender_email=sender, sender_name=name,
                    thread_id=thread,
                    thread_identifies=self._name_identifies_people(company_id, sender),
                    source="email",
                    # Enough to show a founder where a fact came from and to open it:
                    # who sent it, what it was called, when. Kept small on purpose - this
                    # is written onto every edge the message produces.
                    source_ref={"email_id": str(row.get("id") or ""),
                                "from": name or sender,
                                "subject": (row.get("subject") or "")[:120],
                                "at": row.get("received_at")})
            except Exception as e:
                # Left unmarked on purpose - the next run retries it rather than losing it.
                log.warning(f"inbox ingest failed for {row.get('id')}: {e}")
                continue
            read += 1
            cards += int(counts.get("entities") or 0)
            # THEY WROTE TO US - recorded beside what they said, not instead of it.
            #
            # `ingest_email` resolves this person internally and returns counts rather than
            # the card, so the card is looked up again here. That is one indexed read on an
            # address we already hold, against the alternative of changing a return type
            # four callers depend on - and reciprocity is the signal worth the read: an
            # address we have written to is an address book entry, one that has written
            # back is a relationship.
            try:
                card = self._graph.person_by_email(company_id, sender)
                if card:
                    self._graph.note_contact(card, "inbound", row.get("received_at"))
            except Exception as e:
                log.debug(f"inbound contact not recorded for {sender}: {e}")
            if thread:
                threads_seen.add(thread)
            self._mark(row["id"], correspondence=counts.get("correspondence"))

        folded = self._reconcile_mentions(company_id, {r for r in threads_seen if r})
        log.info(f"inbox memory: {read} message(s) read, {skipped} with nothing to read"
                 + (f", {folded} mention card(s) folded into their person" if folded else ""))
        return {"read": read, "skipped": skipped, "cards": cards, "folded": folded}

    def _note_outbound(self, company_id: str, row: dict) -> bool:
        """A person we wrote to, carded - WITHOUT reading a word of what we said.

        NO MODEL CALL, AND THAT IS THE DESIGN RATHER THAN A SAVING. What an inbound message
        is worth is in its content: what they asked, what they promised, how they sound.
        What an outbound message is worth is the fact that it happened - we know this
        person well enough to write to them - and that is already in the To header. Reading
        the body would spend an LLM call per sent message, on a budget shared with work the
        founder is waiting on, to extract our own words and file them under somebody else's
        name, where a later reader would take them for something that person said.

        So this creates or reinforces one card, keyed on the recipient's address, and stops.
        A sent folder is the biggest single source of warm paths a company has and it costs
        nothing to read this way.

        Skipped when the recipient is one of us: a founder mailing themselves, a note to a
        colleague, anything to an address the reply path already knows as ours. The check is
        the one `MemoryIngestService` uses, deliberately - a second answer to "who are we"
        would drift, and the drift shows up as the founder appearing in their own graph as
        an outsider.
        """
        to = (row.get("original_to") or "").strip().lower()
        if not to:
            return False
        from app.services.memory.memory_ingest_service import MemoryIngestService
        if MemoryIngestService._is_us(company_id, to):
            return False

        raw = row.get("raw")
        if not isinstance(raw, dict):
            try:
                raw = json.loads(raw or "{}")
            except Exception:
                raw = {}
        name = str(raw.get("to_name") or "").strip()
        thread = str(row.get("thread_id") or "").strip()
        try:
            person = self._graph.resolve_person(
                company_id, to, name=name, thread_id=thread,
                # NOT thread_identifies. That flag says a repeated NAME in a thread is
                # evidence of the same person, which is a claim about how one route
                # addresses people. Here the address came off the To header and is already
                # certain, so there is nothing for it to settle and nothing to risk.
                thread_identifies=False)
            if not person:
                return False
            self._graph.note_contact(person, "outbound", row.get("received_at"))
        except Exception as e:
            log.warning(f"outbound card failed for {to}: {e}")
            return False
        return True

    def _reconcile_mentions(self, company_id: str, thread_ids: set[str]) -> int:
        """Fold a bare mention card into the participant it names.

        ORDER OF ARRIVAL, not a flaw in the evidence. When the FIRST message of a thread is
        read, no card carries that thread yet - so a colleague named in it has no participant
        to match and a bare card opens. Later messages bind correctly, but the early card
        stays and keeps collecting: measured on the live mailbox, "Rustam" ended with
        eighteen relationships and no address while "Rustam (Basecamp)" held nine addresses.
        One person, two half-cards, and the founder shown whichever was matched first.

        This closes the loop once the thread's participants are known, using exactly the
        evidence the ingest uses: same conversation, same name once the tool's decoration is
        removed. A bare card that matches nobody in the thread is left alone - it is someone
        we have genuinely only heard about.
        """
        from app.services.memory.memory_ingest_service import MemoryIngestService

        folded = 0
        for tid in thread_ids:
            # Participants: cards built from someone's own mail in THIS conversation. A bare
            # card carries no thread of its own - it was made by the extraction, which does
            # not know where it is - so the match runs from the participant outwards rather
            # than by looking for bare cards in the thread.
            participants = [p for p in self._graph.people_in_thread(company_id, tid)
                            if (p.get("attributes") or {}).get("emails")]
            for p in participants:
                for key in MemoryIngestService._sender_keys(p.get("name") or ""):
                    for cand in self._graph.find_people(company_id, key, limit=6):
                        if cand["id"] == p["id"]:
                            continue
                        if (cand.get("attributes") or {}).get("emails"):
                            # Two people who each write in - genuinely separate until
                            # something links them. Never folded here.
                            continue
                        if (cand.get("name") or "").strip().lower() != key:
                            continue
                        if self._fold(company_id, cand, p):
                            folded += 1
        return folded

    def _fold(self, company_id: str, dead: dict, keep: dict) -> bool:
        """Move a card's relationships onto another, then remove it.

        Edges are repointed one at a time and a failure is survivable: the same relation can
        already exist on the target, and a unique constraint rejecting the duplicate is the
        correct outcome, not an error. An earlier bulk version updated them in one statement,
        so a single conflict aborted the batch and the edges died with the card - which is
        how Rustam's history was lost once already.
        """
        moved = 0
        for col in ("src_id", "dst_id"):
            try:
                rows = (self._db.table("graph_edges").select("id")
                        .eq("company_id", company_id).eq(col, dead["id"])
                        .limit(200).execute().data or [])
            except Exception as e:
                log.warning(f"fold: could not list edges: {e}")
                return False
            for row in rows:
                try:
                    self._db.table("graph_edges").update({col: keep["id"]}) \
                        .eq("id", row["id"]).execute()
                    moved += 1
                except Exception:
                    # Already present on the target - the relationship survives either way.
                    try:
                        self._db.table("graph_edges").delete().eq("id", row["id"]).execute()
                    except Exception as e:
                        log.debug(f"fold: duplicate edge left in place: {e}")
        try:
            self._db.table("graph_entities").delete().eq("id", dead["id"]).execute()
        except Exception as e:
            log.warning(f"fold: delete failed: {e}")
            return False
        log.info(f"inbox memory: folded '{dead.get('name')}' into "
                 f"'{keep.get('name')}' ({moved} relationship(s) moved)")
        return True

    def _name_identifies_people(self, company_id: str, address: str) -> bool:
        """Whether a display name on this route names a PERSON or names the tool.

        The thread+name pairing only holds where the name distinguishes participants. On
        `replies.app.basecamp.com` the live mailbox shows Rustam, Rachel, Yash and Adam - the
        route carries people, and a repeated name in one conversation is one of them. A route
        that signs everything "Notifications" carries no people, and the same pairing would
        fuse an entire thread into a single invented person.

        ASKED OF THE DATA, NOT OF A LIST. A hardcoded set of known project tools would be
        wrong the first time a founder connects one nobody thought of, and wrong in the
        dangerous direction - an unknown tool would fall through to whatever the default is.
        Counting the distinct names a route has actually used answers it for any tool,
        including tomorrow's, and answers it the same way for all of them.
        """
        domain = (address or "").split("@")[-1].strip().lower()
        if not domain:
            return False
        if domain in self._route_names:
            return self._route_names[domain]
        try:
            rows = (self._db.table("inbound_emails").select("from_name")
                    .eq("company_id", company_id).ilike("reply_to", f"%@{domain}")
                    .not_.is_("from_name", "null").limit(200).execute().data or [])
        except Exception as e:
            log.debug(f"route name check failed for {domain}: {e}")
            return False
        names = {str(r.get("from_name") or "").strip().lower() for r in rows}
        names.discard("")
        # One name for the whole route is the tool signing its own mail. Two or more means
        # the route is naming the humans behind it.
        verdict = len(names) > 1
        self._route_names[domain] = verdict
        log.info(f"route {domain}: {len(names)} distinct sender name(s) -> "
                 f"{'names identify people' if verdict else 'name is the tool itself'}")
        return verdict

    def _pending(self, company_id: str, limit: int) -> list[dict]:
        """Unread messages that are correspondence, newest first.

        BULK MAIL IS EXCLUDED, and the triage's own verdict decides which. Left in, the run
        opens a person card for every sender that ever mailed the company: measured on the
        connected mailbox, the first 11 messages produced cards for Indeed, The Washington
        Post, Groww Digest and Tata CLiQ Fashion - none of them people, all of them now
        competing with real clients for Alex's attention.

        `attention='drop'` is the answer the triage already reached about exactly this
        question, on 341 of the 469 messages on file. Asking it again with a second rule -
        a sender allowlist, a "noreply" match, a bulk-header check - would mean two places
        deciding what counts as real mail, and the two drifting apart is what puts a client
        in the dropped pile.

        SENT MAIL IS ADMITTED WITHOUT AN `attention` VERDICT, because it will never have
        one: the filter and the judge both select `source='inbox'`, so a sent row keeps
        attention NULL for ever. And NULL is not merely absent here - `attention <> 'drop'`
        evaluates to NULL for those rows rather than true, so a plain `neq` silently
        excludes every one of them. Measured on the first seven sent rows written: 7 on
        file, 7 never ingested, 7 with attention NULL, 0 returned by this query.

        That is why the condition is a disjunction rather than a loosened `neq`. Widening
        it to "or attention is null" would have worked and would also have admitted inbox
        mail nobody has judged yet - which is the newsletters this method exists to keep
        out, arriving through the door built for outbound.
        """
        try:
            return (self._db.table("inbound_emails")
                    .select("id,subject,source,original_from,original_to,reply_to,"
                            "from_name,raw,attention,thread_id,received_at")
                    .eq("company_id", company_id)
                    .is_("memory_ingested_at", "null")
                    .or_("source.eq.sent,attention.neq.drop")
                    .order("received_at", desc=True).limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"inbox ingest: could not list pending mail: {e}")
            return []

    @staticmethod
    def _text(row: dict) -> str:
        raw = row.get("raw")
        if not isinstance(raw, dict):
            try:
                raw = json.loads(raw or "{}")
            except Exception:
                raw = {}
        # THE WORDS, not the markup. Most mail here has no plain-text part, and reading
        # the HTML body directly handed a doctype to the model that decides whether a
        # person wrote this - see app/core/email_text.
        from app.core.email_text import body_of
        body = " ".join(body_of(raw).split())[:_MAX_BODY]
        subject = (row.get("subject") or "").strip()
        return f"Subject: {subject}\n\n{body}".strip()

    def _mark(self, row_id: str, *, correspondence: bool | None = None) -> None:
        """Record that this message was read, and what it turned out to be.

        The verdict is written HERE rather than left implicit, because everything downstream
        that needs "was this a person writing to us" was otherwise re-deciding it from
        whatever it had - and the closest stand-in, whether the sender has a contact card,
        promotes every later message from that address on the strength of one earlier one.
        """
        patch: dict = {"memory_ingested_at": datetime.now(timezone.utc).isoformat()}
        if correspondence is not None:
            patch["is_correspondence"] = bool(correspondence)
        try:
            self._db.table("inbound_emails").update(patch).eq("id", row_id).execute()
        except Exception as e:
            # An older database without the column must not cost us the ingest mark, or the
            # message is read again on every pass forever.
            log.debug(f"inbox ingest: could not mark {row_id} fully: {e}")
            try:
                self._db.table("inbound_emails").update(
                    {"memory_ingested_at": patch["memory_ingested_at"]}
                ).eq("id", row_id).execute()
            except Exception as e2:
                log.warning(f"inbox ingest: could not mark {row_id}: {e2}")
