"""
Knowledge graph store - entities and the relationships between them.

The one thing recall can't do is follow a CONNECTION. This makes that possible:
resolve_or_create_entity de-duplicates by meaning (so "NCA" and "NCA Excavating" become
one node, not two), add_edge records a relationship once and strengthens it on repeat, and
neighbors() walks outward from a node to return the connected picture. Types and relations
are whatever the model wrote - nothing here is a fixed schema.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.embedding_client import embed_text
from app.core.logger import get_logger

log = get_logger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class GraphRepository(BaseRepository):

    def __init__(self):
        super().__init__("graph_entities")
        self._edges = "graph_edges"

    # ── People, resolved by address rather than by name ──────────────────────────

    def person_by_email(self, company_id: str, email: str) -> dict | None:
        """The person this address belongs to, or None.

        ONE ADDRESS BELONGS TO ONE PERSON, and that is the only identity claim in this file
        that is actually certain. Everything else here resolves by name, containment or
        embedding - which is right for a company, a deliverable or a goal, and wrong for a
        human being: "Reese" is our SEO specialist and also, one day, somebody at a client,
        and an exact name match would pour one's history into the other's.

        The reverse - one PERSON having several addresses - is normal and expected, which is
        why the store is a list. Nothing here concludes that two different addresses are two
        different people; it concludes nothing at all about them, which is the honest answer
        until something links them.
        """
        addr = (email or "").strip().lower()
        if not (company_id and addr):
            return None
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("type", "person")
                    .contains("attributes", {"emails": [addr]})
                    .limit(1).execute().data or [])
            return rows[0] if rows else None
        except Exception as e:
            log.debug(f"person_by_email lookup failed: {e}")
            return None

    def person_in_thread(self, company_id: str, thread_id: str, name: str) -> dict | None:
        """The person already writing under this name in this conversation, or None.

        SOME TOOLS MINT A NEW REPLY ADDRESS FOR EVERY MESSAGE. Measured on the live mailbox:
        one Basecamp conversation carries nine addresses for Rustam and six for Rachel - not
        one per project, one per MESSAGE - so treating the address as the identity turns one
        colleague into nine strangers, and the founder is asked "which Rustam?" about a man
        there is only one of.

        The pairing of a conversation and a display name is evidence, not a guess. The thread
        is Gmail's own grouping of a single exchange, and the name is what the sender put on
        it; the same exchange showing Rachel and Rustam under their own names is the system
        distinguishing two people, and this reads that rather than overriding it. Two
        different Rachels writing into one thread under one identical name is not a case that
        occurs - and if it ever did, the reply addresses would not be the thing that saved us.

        The caller must first establish that names on this route identify PEOPLE at all -
        see InboxMemoryIngest._name_identifies_people. Where a tool signs everything
        "Notifications", this pairing would fuse a whole thread into one invented person.
        """
        nm = (name or "").strip().lower()
        tid = (thread_id or "").strip()
        if not (company_id and tid and nm):
            return None
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("type", "person")
                    .contains("attributes", {"threads": [tid]})
                    .limit(20).execute().data or [])
        except Exception as e:
            log.debug(f"person_in_thread lookup failed: {e}")
            return None
        for r in rows:
            names = {(r.get("name") or "").strip().lower(),
                     *[str(a).strip().lower() for a in (r.get("aliases") or [])]}
            if nm in names:
                return r
        return None

    def people_in_thread(self, company_id: str, thread_id: str) -> list[dict]:
        """Everyone already known to write in this conversation.

        The people in a thread are the people a message in it is most likely talking about.
        Without this, Rachel's email naming Rustam creates a second Rustam - one card holding
        his nine addresses and no story, another holding twenty relationships and no way to
        reach him - because the extraction sees a name and the name alone may never merge.
        Being a participant in the same exchange is the evidence that makes it safe.
        """
        tid = (thread_id or "").strip()
        if not (company_id and tid):
            return []
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("type", "person")
                    .contains("attributes", {"threads": [tid]})
                    .limit(20).execute().data or [])
        except Exception as e:
            log.debug(f"people_in_thread lookup failed: {e}")
            return []

    def note_person_thread(self, entity: dict, thread_id: str) -> None:
        """Remember that this person writes in this conversation, so the next message from
        them - under a fresh address - lands on the card instead of starting another."""
        tid = (thread_id or "").strip()
        if not (entity and tid):
            return
        attrs = dict(entity.get("attributes") or {})
        threads = [str(t) for t in (attrs.get("threads") or []) if t]
        if tid in threads:
            return
        attrs["threads"] = threads + [tid]
        try:
            self._db.table(self._table).update({"attributes": attrs, "updated_at": _now()}) \
                .eq("id", entity["id"]).execute()
            entity["attributes"] = attrs
        except Exception as e:
            log.debug(f"note_person_thread failed: {e}")

    def resolve_person(self, company_id: str, email: str, *, name: str = "",
                       attributes: dict | None = None, thread_id: str = "",
                       thread_identifies: bool = False) -> dict | None:
        """Find the person this address belongs to, or start a card for them.

        NEVER MATCHES ON NAME ALONE. A new address produces a new person even when the name
        is one we have seen - two cards for one human is merely incomplete, and Alex says so
        ("I don't know much about them yet"); one card for two humans is wrong, and she says
        the wrong thing confidently, to the wrong person's face.

        `thread_id` narrows that to the one case where a repeated name IS evidence: the same
        conversation. Passing it without `thread_identifies` does nothing - the caller has to
        have established that names on this route belong to people rather than to the tool
        doing the sending.

        Outside that pairing, `name` is stored and not searched: it is how the founder refers
        to them and how a digest should name them, a label on the card, never its key.
        """
        addr = (email or "").strip().lower()
        if not (company_id and addr):
            return None

        # 1. The address itself - certain, and cheap.
        found = self.person_by_email(company_id, addr)

        # 2. Failing that, the same name in the same conversation. Only reached for an
        # address never seen before, which is exactly the per-message-token case.
        if not found and thread_identifies and thread_id and name:
            found = self.person_in_thread(company_id, thread_id, name)
            if found:
                # The new token joins the person it actually belongs to, so the card
                # accumulates a history instead of the graph accumulating strangers.
                self.add_person_email(found, addr)

        if found:
            self._reinforce_entity(found, name or (found.get("name") or ""), attributes)
            if thread_id:
                self.note_person_thread(found, thread_id)
            return found

        # A name we can show, falling back to the address itself. Not the local part
        # prettified: "rachel-dn1aqt8x4xat" is not a name, and inventing one from a routing
        # address puts a string in front of the founder that nobody chose.
        label = (name or "").strip() or addr
        attrs = {**(attributes or {}), "emails": [addr]}
        if thread_id:
            attrs["threads"] = [thread_id]
        return self._create_entity(company_id, "person", label,
                                   embed_text(f"person: {label}"), attrs)

    def add_person_email(self, entity: dict, email: str) -> bool:
        """Record another address for someone we already know.

        Called only where something ACTUALLY links the two - the same message carrying both,
        or an answer from the founder. There is no inference here and there must not be: a
        merge is the one operation in this file that cannot be undone by observing more.
        """
        addr = (email or "").strip().lower()
        if not (entity and addr):
            return False
        attrs = dict(entity.get("attributes") or {})
        emails = [str(e).strip().lower() for e in (attrs.get("emails") or []) if e]
        if addr in emails:
            return False
        attrs["emails"] = emails + [addr]
        try:
            self._db.table(self._table).update({"attributes": attrs, "updated_at": _now()}) \
                .eq("id", entity["id"]).execute()
            # The caller's copy has to move with the row. Folding nine addresses onto one
            # card means nine calls, and each one reads `entity` again - left stale, every
            # call would rebuild the list from the original single address and the last
            # write would win with one address instead of nine. The same staleness let
            # note_person_thread overwrite the addresses with an older attributes blob.
            entity["attributes"] = attrs
            return True
        except Exception as e:
            log.warning(f"add_person_email failed: {e}")
            return False

    #: The ways we can have been in touch, weakest evidence first. Order matters: it is
    #: the order `contact_strength` reads them in, and the order a founder would rank them.
    CONTACT_CHANNELS = ("outbound", "inbound", "meeting")

    def note_contact(self, entity: dict, channel: str, when: str | None) -> bool:
        """Record one contact with this person - which way, how often, when first and last.

        WHAT A WARM PATH IS ACTUALLY MADE OF. That a card exists answers "do we know anyone
        at acme.com". It does not answer the only question that follows, which is whether
        it is worth asking them - and those are not close. Someone we sat in a meeting with
        last month and someone who was cc'd on one email two years ago produce the same
        card, and a graph that hands the founder both with equal confidence will be wrong
        often enough to stop being used.

        THREE CHANNELS, BECAUSE THEY ARE NOT THE SAME EVIDENCE:

          outbound  we wrote to them. Proof we had a reason to, and nothing more - a cold
                    email we sent is also outbound.
          inbound   they wrote to us. Reciprocity, which is the first real evidence that
                    the relationship exists outside our own address book.
          meeting   we were in a room, or a call, together. The strongest of the three and
                    the hardest to fake: somebody had to accept an invitation.

        Counted rather than overwritten, and `first_at` kept, because the shape over time
        is the signal - five emails last week and five spread over three years are
        different relationships. The caller's copy is updated with the row, for the same
        reason `add_person_email` does it: several messages to one person in a single pass
        each re-read `entity`, and a stale copy rebuilds the count from the original value
        every time, so the last write lands a count of one.
        """
        if not entity or channel not in self.CONTACT_CHANNELS:
            return False
        attrs = dict(entity.get("attributes") or {})
        rec = dict(attrs.get(channel) or {})
        stamp = (when or "").strip() or _now()
        rec["count"] = int(rec.get("count") or 0) + 1
        rec["first_at"] = min(str(rec.get("first_at") or stamp), stamp)
        rec["last_at"] = max(str(rec.get("last_at") or stamp), stamp)
        attrs[channel] = rec
        try:
            self._db.table(self._table).update(
                {"attributes": attrs, "updated_at": _now()}).eq("id", entity["id"]).execute()
            entity["attributes"] = attrs
            return True
        except Exception as e:
            log.warning(f"note_contact({channel}) failed: {e}")
            return False

    def set_contact(self, entity: dict, channel: str, count: int,
                    first_at: str | None, last_at: str | None) -> bool:
        """Replace a channel's totals outright - for backfills, never for live traffic.

        `note_contact` increments, which is right when one message has just arrived and
        wrong when a history is being read: run a backfill twice with an increment and
        every relationship doubles, and nothing about the resulting graph looks broken.
        Reading the true totals out of the messages on file and writing them down is
        idempotent by construction, so a backfill can be re-run after a failure - which is
        the only way anyone would ever want to run one.
        """
        if not entity or channel not in self.CONTACT_CHANNELS or count <= 0:
            return False
        attrs = dict(entity.get("attributes") or {})
        attrs[channel] = {"count": int(count),
                          "first_at": first_at or last_at,
                          "last_at": last_at or first_at}
        try:
            self._db.table(self._table).update(
                {"attributes": attrs, "updated_at": _now()}).eq("id", entity["id"]).execute()
            entity["attributes"] = attrs
            return True
        except Exception as e:
            log.warning(f"set_contact({channel}) failed: {e}")
            return False

    # ── Entities ────────────────────────────────────────────────────────────────

    def resolve_or_create_entity(self, company_id: str, type_: str, name: str,
                                 *, attributes: dict | None = None,
                                 external: bool = False) -> dict | None:
        """Return the existing entity this name refers to, or create it. Resolution is by
        embedding (meaning), so a new mention merges into the node it's really about instead
        of splintering the graph.

        `external` marks a mention that came from OUTSIDE the company - an inbound email, a
        client's message. It blocks one specific merge: an outsider named like one of our own
        staff joining that colleague's card. Inside a founder's own sentence "Reese" does mean
        our SEO specialist and should resolve to her; in a client's email it means whoever
        they know, and the two must not become one node. The direction matters and only one
        direction is dangerous - a colleague's card silently accumulating a stranger's history
        is what would put one client's business in front of another.
        """
        name = (name or "").strip()
        if not name:
            return None
        vec = embed_text(f"{type_}: {name}")
        match = self._best_match(company_id, vec, name)
        if match and external and self._is_staff_card(match):
            # Deliberately NOT resolved: a separate card for the outsider. Two cards for one
            # name is merely untidy; one card for two people is wrong, and wrong in a way
            # nobody would catch by reading the graph later.
            log.info(f"graph: '{name}' from outside kept apart from staff card {match['id']}")
            match = None
        if match:
            self._reinforce_entity(match, name, attributes)
            return match
        attrs = dict(attributes or {})
        if external:
            attrs.setdefault("external", True)
        return self._create_entity(company_id, type_, name, vec, attrs)

    @staticmethod
    def _is_staff_card(entity: dict) -> bool:
        """Whether this node is one of our own AI staff rather than someone we met."""
        attrs = entity.get("attributes") or {}
        if attrs.get("staff") is True:
            return True
        if attrs.get("external") is True:
            return False
        # Fall back to the roster for cards written before staff were marked, so the guard
        # protects the graph that already exists rather than only new rows.
        from app.data.agent_avatars import staff_first_names
        return (entity.get("name") or "").strip().lower() in staff_first_names()

    def _best_match(self, company_id: str, vec, name: str) -> dict | None:
        nl = name.lower().strip()
        # 1. Exact name/alias hit - cheap and certain.
        try:
            rows = (self._db.table(self._table)
                    .select("*").eq("company_id", company_id)
                    .ilike("name", name).limit(1).execute().data or [])
            if rows:
                return rows[0]
        except Exception:
            pass
        # 2. Name containment, word-aware - "NCA" resolves to the existing "NCA Excavating"
        # and vice versa, so a shortened later mention doesn't splinter the node. Guarded by
        # length so tiny tokens ('us', 'AI') don't over-merge, and by a word-boundary check
        # so 'nca' matches 'NCA Excavating' but not an unrelated 'financial' etc.
        if len(nl) >= 3:
            try:
                cands = (self._db.table(self._table)
                         .select("*").eq("company_id", company_id)
                         .ilike("name", f"%{name}%").limit(5).execute().data or [])
                best = None
                for c in cands:
                    cn = (c.get("name") or "").lower()
                    if nl in cn.split() or cn in nl.split() or (len(nl) >= 4 and nl in cn):
                        # Prefer the shortest containing name (closest canonical).
                        if best is None or len(cn) < len(best.get("name") or ""):
                            best = c
                if best:
                    return best
            except Exception:
                pass
        # 3. Embedding - semantic match for differently-worded names.
        if vec is None:
            return None
        try:
            hits = self._db.rpc("match_entities", {
                "p_company_id": company_id, "p_query_embedding": vec,
                "p_match_count": 1, "p_min_similarity": 0.80,
            }).execute().data or []
            if hits:
                return self.get_by_id(hits[0]["id"])
        except Exception as e:
            log.debug(f"entity match failed: {e}")
        return None

    def _create_entity(self, company_id: str, type_: str, name: str, vec,
                       attributes: dict | None) -> dict | None:
        record = {"company_id": company_id, "type": (type_ or "thing").strip().lower(),
                  "name": name, "aliases": [], "attributes": attributes or {}}
        if vec is not None:
            record["embedding"] = vec
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            if "embedding" in record:
                record.pop("embedding", None)
                try:
                    return (self._db.table(self._table).insert(record).execute().data or [None])[0]
                except Exception as e2:
                    log.warning(f"entity create failed: {e2}")
                    return None
            log.warning(f"entity create failed: {e}")
            return None

    def _reinforce_entity(self, entity: dict, name: str, attributes: dict | None) -> None:
        patch: dict = {"mention_count": (entity.get("mention_count") or 1) + 1,
                       "updated_at": _now()}
        # Remember a new surface form as an alias, so it resolves next time too.
        if name.lower() != (entity.get("name") or "").lower():
            aliases = list(entity.get("aliases") or [])
            if name not in aliases:
                aliases.append(name)
                patch["aliases"] = aliases
        if attributes:
            patch["attributes"] = {**(entity.get("attributes") or {}), **attributes}
        try:
            self._db.table(self._table).update(patch).eq("id", entity["id"]).execute()
        except Exception as e:
            log.debug(f"entity reinforce failed: {e}")

    def find_entity(self, company_id: str, query: str) -> dict | None:
        """Resolve a free-text name to the entity it means (for lookups)."""
        return self._best_match(company_id, embed_text(query), (query or "").strip())

    def find_people(self, company_id: str, name: str, *, limit: int = 5) -> list[dict]:
        """EVERY person this name could mean, richest first - not one pick.

        The write path refuses to merge two people who share a name; returning a single card
        here would undo that at the moment it matters. Measured on the live graph: "Rachel"
        is both a card built from her own messages (address, history, an open question about
        pricing) and a bare card made from someone naming her in passing, and `find_entity`
        answered with the bare one - so a founder asking about Rachel would be told the
        company barely knows her.

        Ordered by how much is actually known: a card carrying addresses outranks a card
        that is only a name, because the first was built from messages that person sent.
        The caller is expected to SAY when there is more than one rather than picking - two
        Rachels named out loud is a question a founder answers in three words; the wrong
        Rachel answered confidently is a mistake nobody catches.
        """
        nl = (name or "").strip().lower()
        if not (company_id and nl):
            return []
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("type", "person")
                    .ilike("name", f"%{nl}%").limit(25).execute().data or [])
        except Exception as e:
            log.debug(f"find_people failed: {e}")
            return []

        hits = []
        for r in rows:
            cn = (r.get("name") or "").lower()
            names = {cn, *[str(a).lower() for a in (r.get("aliases") or [])]}
            # Word-aware, so "Rachel" reaches "Rachel (Basecamp)" without "Ann" reaching
            # "Joanna" - a substring match on a first name is how unrelated people merge.
            if any(nl == n or nl in n.split() or nl in n.replace("(", " ").split()
                   for n in names):
                hits.append(r)

        def evidence(r: dict) -> tuple:
            attrs = r.get("attributes") or {}
            return (len(attrs.get("emails") or []), r.get("mention_count") or 0)

        return sorted(hits, key=evidence, reverse=True)[:limit]

    # ── Edges ───────────────────────────────────────────────────────────────────

    def add_edge(self, company_id: str, src_id: str, relation: str, dst_id: str,
                 *, source: str | None = None, attributes: dict | None = None) -> None:
        if not (src_id and dst_id and relation) or src_id == dst_id:
            return
        rel = relation.strip().lower().replace(" ", "_")
        try:
            existing = (self._db.table(self._edges).select("id, weight")
                        .eq("company_id", company_id).eq("src_id", src_id)
                        .eq("relation", rel).eq("dst_id", dst_id).limit(1).execute().data or [])
            if existing:
                self._db.table(self._edges).update({
                    "weight": (existing[0].get("weight") or 1) + 1, "updated_at": _now(),
                }).eq("id", existing[0]["id"]).execute()
                return
            self._db.table(self._edges).insert({
                "company_id": company_id, "src_id": src_id, "relation": rel,
                "dst_id": dst_id, "source": source, "attributes": attributes or {},
            }).execute()
        except Exception as e:
            log.debug(f"add_edge failed: {e}")

    # ── Traversal ───────────────────────────────────────────────────────────────

    def neighbors(self, company_id: str, entity_id: str, *, depth: int = 2,
                  limit_per_hop: int = 40) -> dict:
        """The connected picture around an entity: nodes and edges within `depth` hops,
        following relationships in BOTH directions. Returns {entities: {id: node},
        edges: [{src, relation, dst}]}."""
        entities: dict[str, dict] = {}
        edges: list[dict] = []
        seen_edges: set = set()
        frontier = {entity_id}
        root = self.get_by_id(entity_id)
        if root:
            entities[entity_id] = root

        for _ in range(max(1, depth)):
            if not frontier:
                break
            ids = list(frontier)
            frontier = set()
            try:
                out = (self._db.table(self._edges)
                       .select("src_id, relation, dst_id, weight")
                       .eq("company_id", company_id)
                       .in_("src_id", ids).limit(limit_per_hop).execute().data or [])
                inc = (self._db.table(self._edges)
                       .select("src_id, relation, dst_id, weight")
                       .eq("company_id", company_id)
                       .in_("dst_id", ids).limit(limit_per_hop).execute().data or [])
            except Exception as e:
                log.debug(f"neighbors query failed: {e}")
                break
            for e in out + inc:
                key = (e["src_id"], e["relation"], e["dst_id"])
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                edges.append(e)
                for nid in (e["src_id"], e["dst_id"]):
                    if nid not in entities:
                        frontier.add(nid)

            # Load the newly discovered nodes.
            new_ids = [nid for nid in frontier if nid not in entities]
            if new_ids:
                try:
                    rows = (self._db.table(self._table)
                            .select("id, type, name, attributes, mention_count")
                            .in_("id", new_ids).execute().data or [])
                    for r in rows:
                        entities[r["id"]] = r
                except Exception:
                    pass
        return {"entities": entities, "edges": edges}

    def stats(self, company_id: str) -> dict:
        try:
            e = (self._db.table(self._table).select("id", count="exact")
                 .eq("company_id", company_id).execute()).count or 0
            r = (self._db.table(self._edges).select("id", count="exact")
                 .eq("company_id", company_id).execute()).count or 0
            return {"entities": e, "edges": r}
        except Exception:
            return {"entities": 0, "edges": 0}
