"""
Knowledge graph - extraction and lookup.

extract() reads real text (a conversation, a deliverable, a decision) and writes the named
entities and the relationships between them into the graph, resolving each entity to the
node it's really about. lookup() goes the other way: resolve a name and return its
connected picture for Alex to read.

The extraction is pure LLM judgement over what the text actually says - no fixed list of
entity types or relations, and nothing inferred that isn't stated. The classify runs on
Groq's llama (a reasoning model spends its whole budget thinking and returns empty JSON).
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger

log = get_logger(__name__)


class GraphService:

    def __init__(self):
        from app.repositories.graph_repository import GraphRepository
        self._graph = GraphRepository()

    # ── Extraction (text → graph) ──────────────────────────────────────────────

    def extract(self, company_id: str, text: str, *, source: str = "conversation") -> dict:
        text = (text or "").strip()
        if len(text) < 20:
            return {"entities": 0, "edges": 0}
        parsed = self._llm_extract(text)
        ents = parsed.get("entities") or []
        rels = parsed.get("relationships") or []
        if not ents:
            return {"entities": 0, "edges": 0}

        # Resolve every entity to a node (dedup by meaning), keyed by the name the LLM used.
        node_by_name: dict[str, dict] = {}
        for e in ents:
            name = (e.get("name") or "").strip()
            if not name:
                continue
            node = self._graph.resolve_or_create_entity(
                company_id, (e.get("type") or "thing"), name,
                attributes=e.get("attributes") if isinstance(e.get("attributes"), dict) else None)
            if node:
                node_by_name[name.lower()] = node

        edges = 0
        for r in rels:
            src = node_by_name.get((r.get("source") or "").strip().lower())
            dst = node_by_name.get((r.get("target") or "").strip().lower())
            rel = (r.get("relation") or "").strip()
            if src and dst and rel:
                self._graph.add_edge(company_id, src["id"], rel, dst["id"], source=source)
                edges += 1
        return {"entities": len(node_by_name), "edges": edges}

    _SYS = (
        "Extract the real ENTITIES and the RELATIONSHIPS between them from the text. "
        "Entities are concrete named things - a company, a client, a person, a competitor, "
        "a product, a deliverable, a goal, a decision. Give each a short lowercase type. "
        "Relationships connect two of those entities as (source, relation, target), relation "
        "a short verb phrase (e.g. is_client_of, wrote, competes_with, owns, works_on, "
        "depends_on). ONLY what the text actually states - never infer a fact that isn't "
        "there, and skip generic/abstract nouns. If nothing concrete, return empty lists.\n"
        'Return ONLY JSON: {"entities": [{"name": "", "type": ""}], '
        '"relationships": [{"source": "", "relation": "", "target": ""}]}'
    )

    def _llm_extract(self, text: str) -> dict:
        from app.agents.ceo_agent import _llm_call, GROQ_MODEL
        msgs = [{"role": "system", "content": self._SYS},
                {"role": "user", "content": text[:4000]}]
        # Groq's llama is fast and returns clean JSON - try it first. It has a daily token
        # cap on the free tier though, so fall back to the primary (a reasoning model) with
        # a bigger budget (it needs room for its reasoning AND the JSON) when Groq is
        # unavailable, so extraction keeps working instead of silently stopping.
        for attempt in (
            lambda: _llm_call(False, model=GROQ_MODEL, messages=msgs, temperature=0, max_tokens=900),
            lambda: _llm_call(True, provider_override="cerebras", messages=msgs,
                              temperature=0, max_tokens=1500),
        ):
            try:
                resp = attempt()
                raw = (resp.choices[0].message.content or "").strip()
                m = re.search(r"\{.*\}", raw, re.S)
                data = json.loads(m.group(0)) if m else {}
                if isinstance(data, dict) and (data.get("entities") or data.get("relationships") is not None):
                    return data
            except Exception as e:
                log.debug(f"graph extract attempt failed: {e}")
        return {}

    # ── Lookup (graph → readable picture) ──────────────────────────────────────

    def lookup(self, company_id: str, query: str, *, depth: int = 2) -> dict:
        # A NAME CAN MEAN MORE THAN ONE PERSON, and the graph deliberately keeps them apart
        # rather than merging on a name. Picking one silently here would spend that care at
        # the exact moment it was meant to pay off: on the live graph "Rachel" is a client
        # who writes in AND a bare card made from a passing mention, and answering with
        # either alone tells the founder something false about the other.
        people = self._graph.find_people(company_id, query)

        # AMBIGUOUS MEANS TWO PEOPLE WE ACTUALLY KNOW, not two rows. A card with no address
        # was made by somebody NAMING this person in passing; it is an unresolved reference,
        # not a rival identity, and it holds nothing that could be confused with the other.
        # Counting it made Alex ask "which Rachel?" between a client with six addresses and
        # a bare row - a question with no useful answer, about a distinction the founder
        # cannot see. Two cards that each carry addresses is the real case (one name, two
        # working addresses, nothing linking them) and that question is worth asking.
        known = [p for p in people if ((p.get("attributes") or {}).get("emails"))]
        if len(known) > 1:
            return {"found": True, "ambiguous": True, "query": query,
                    "candidates": [self._who(p) for p in known]}
        node = (known[0] if known else (people[0] if people else None)) \
            or self._graph.find_entity(company_id, query)
        if not node:
            return {"found": False, "query": query}
        graph = self._graph.neighbors(company_id, node["id"], depth=depth)
        ents = graph["entities"]
        # Group the relationships around the focal node into readable lines.
        rels: list[str] = []
        for e in graph["edges"]:
            s = ents.get(e["src_id"], {}).get("name") or "?"
            d = ents.get(e["dst_id"], {}).get("name") or "?"
            rels.append(f"{s} -{e['relation']}→ {d}")
        return {
            "found": True,
            "entity": {"name": node.get("name"), "type": node.get("type"),
                       "attributes": node.get("attributes") or {}},
            "connected_count": len(ents) - 1,
            "relationships": rels[:60],
        }

    def _who(self, person: dict) -> dict:
        """One candidate, described by what actually distinguishes them from the others.

        The addresses are the point: two cards named "Rachel" are indistinguishable until
        the thing that separates them is shown, and it is what the founder recognises.
        """
        attrs = person.get("attributes") or {}
        emails = [str(e) for e in (attrs.get("emails") or [])]
        rels: list[str] = []
        try:
            graph = self._graph.neighbors(person["company_id"], person["id"], depth=1)
            ents = graph["entities"]
            for e in graph["edges"][:8]:
                s = ents.get(e["src_id"], {}).get("name") or "?"
                d = ents.get(e["dst_id"], {}).get("name") or "?"
                rels.append(f"{s} -{e['relation']}→ {d}")
        except Exception as ex:
            log.debug(f"candidate context skipped: {ex}")
        return {"name": person.get("name"), "emails": emails,
                "known_by": "their own messages" if emails else "a passing mention",
                "context": rels}
