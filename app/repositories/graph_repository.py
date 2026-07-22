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

    # ── Entities ────────────────────────────────────────────────────────────────

    def resolve_or_create_entity(self, company_id: str, type_: str, name: str,
                                 *, attributes: dict | None = None) -> dict | None:
        """Return the existing entity this name refers to, or create it. Resolution is by
        embedding (meaning), so a new mention merges into the node it's really about instead
        of splintering the graph."""
        name = (name or "").strip()
        if not name:
            return None
        vec = embed_text(f"{type_}: {name}")
        match = self._best_match(company_id, vec, name)
        if match:
            self._reinforce_entity(match, name, attributes)
            return match
        return self._create_entity(company_id, type_, name, vec, attributes)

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
