"""
Unified memory ingest - one extraction per turn, three memories fed.

Capture used to depend on Alex choosing to call record_decision / record_observation, so a
real decision could slip by unrecorded. This runs in the background on every substantive
turn and captures reliably, without a keyword trigger: a single LLM pass reads the turn and
returns the named entities+relationships (knowledge graph), any consequential decisions, and
any trackable facts/events (temporal) - each written to its own store. One call, not three,
which matters when the fast model's daily budget is finite.

Strict by design: most turns yield nothing for decisions/observations, and that's correct -
only a genuine consequential choice becomes a decision, only a fact worth watching over time
becomes an observation. Nothing is inferred that the turn doesn't actually say, and a
near-duplicate decision is skipped rather than piled up.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

_SYS = (
    "Read the text and extract structured memory. Capture ONLY what the text actually "
    "states - never infer facts that aren't there. Return four lists (any may be empty):\n"
    '- "entities": concrete named things (company, client, person, competitor, product, '
    "deliverable, goal, decision) with a short lowercase \"type\". EVERY named person gets "
    "an entity, including ones mentioned only in passing - a person dropped here is a person "
    "the company no longer knows about.\n"
    '- "relationships": links between two of those entities as {source, relation, target}, '
    "relation a short verb phrase (is_client_of, wrote, competes_with, owns, works_on).\n"
    "  When the text describes who works under whom, keep the chain intact: record the "
    "person-to-person link (reports_to / manages) AND each person's own link to what they "
    "handle. Never shortcut a senior person straight to a junior person's area - "
    "'Parker leads, Kai runs Meta ads' is parker→manages→kai plus kai→runs→meta ads, "
    "NOT parker→manages→meta ads, which erases Kai.\n"
    '- "decisions": ONLY a genuine consequential choice that was made - a direction chosen, '
    "a strategy locked, something explicitly ruled out. Each {summary, decision, rationale}. "
    "Routine tasks, drafts and questions are NOT decisions. Usually empty.\n"
    '- "observations": ONLY a fact or event worth tracking over time - a competitor price, a '
    "metric as-of-now, a recurring ask. Each {subject, detail, kind:'fact'|'event', date}. "
    "Usually empty.\n"
    '  "date" is optional and ONLY for something that happens on a specific day the text '
    "actually pins down - a launch, a deadline, a meeting, a review, a renewal, a trip. "
    "Resolve it against TODAY (given below) into YYYY-MM-DD, including relative wording "
    "('next Tuesday', 'end of the month', 'in three weeks'). If the text does not pin a day, "
    "omit the field - never guess one, and never date a fact that simply is the case.\n"
    'Return ONLY JSON: {"entities":[],"relationships":[],"decisions":[],"observations":[]}'
)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class MemoryIngestService:

    def __init__(self):
        from app.repositories.graph_repository import GraphRepository
        from app.repositories.decision_repository import DecisionRepository
        from app.repositories.temporal_repository import TemporalRepository
        self._graph = GraphRepository()
        self._decisions = DecisionRepository()
        self._temporal = TemporalRepository()

    def ingest(self, company_id: str, text: str, *, source: str = "conversation") -> dict:
        text = (text or "").strip()
        if len(text) < 40:
            return {}
        parsed = self._extract(text)
        if not parsed:
            return {}

        counts = {"entities": 0, "edges": 0, "decisions": 0, "observations": 0}

        # 1. Knowledge graph.
        node_by_name: dict[str, dict] = {}
        for e in (parsed.get("entities") or []):
            nm = (e.get("name") or "").strip()
            if not nm:
                continue
            node = self._graph.resolve_or_create_entity(company_id, e.get("type") or "thing", nm)
            if node:
                node_by_name[nm.lower()] = node
                counts["entities"] += 1
        for r in (parsed.get("relationships") or []):
            s = node_by_name.get((r.get("source") or "").strip().lower())
            d = node_by_name.get((r.get("target") or "").strip().lower())
            rel = (r.get("relation") or "").strip()
            if s and d and rel:
                self._graph.add_edge(company_id, s["id"], rel, d["id"], source=source)
                counts["edges"] += 1

        # 2. Decisions - skip a near-duplicate of one already recorded.
        for dec in (parsed.get("decisions") or []):
            summary = (dec.get("summary") or "").strip()
            decision = (dec.get("decision") or "").strip()
            if not summary or not decision or self._decision_exists(company_id, summary):
                continue
            self._decisions.record(company_id, summary, decision,
                                   rationale=(dec.get("rationale") or "").strip() or None,
                                   decided_by="auto-captured")
            counts["decisions"] += 1

        # 3. Observations (temporal timeline).
        for obs in (parsed.get("observations") or []):
            subject = (obs.get("subject") or "").strip()
            detail = (obs.get("detail") or "").strip()
            if not subject or not detail:
                continue
            # A dated event is stamped with the day it HAPPENS, not the day it was
            # mentioned - that's what makes it findable later as "landing soon" rather
            # than something only a keyword search would ever surface again.
            when = (obs.get("date") or "").strip()
            observed_at = f"{when}T00:00:00+00:00" if _DATE_RE.match(when) else None
            kind = obs.get("kind") or "fact"
            if observed_at and kind != "event":
                kind = "event"
            self._temporal.record(company_id, subject, detail,
                                  kind=kind, observed_at=observed_at, source=source)
            counts["observations"] += 1

        return counts

    def _decision_exists(self, company_id: str, summary: str) -> bool:
        try:
            hits = self._decisions.recall(company_id, summary, limit=1)
            # recall returns match rows with 'similarity' when semantic; a very close hit
            # means it's already on record.
            return bool(hits) and float(hits[0].get("similarity") or 0) > 0.9
        except Exception:
            return False

    def _extract(self, text: str) -> dict:
        from app.agents.ceo_agent import _llm_call, GROQ_MODEL
        # Today is part of the instruction, not the content - without it a relative date
        # ("next Tuesday", "in three weeks") can't be resolved and the event is lost.
        today = datetime.now(timezone.utc).date().isoformat()
        msgs = [{"role": "system", "content": f"{_SYS}\n\nTODAY is {today}."},
                {"role": "user", "content": text[:4000]}]
        # Groq first (fast, clean JSON); fall back to the primary reasoning model with a
        # bigger budget when Groq's daily cap is hit, so capture never silently stops.
        for attempt in (
            lambda: _llm_call(False, model=GROQ_MODEL, messages=msgs, temperature=0, max_tokens=1000),
            lambda: _llm_call(True, provider_override="cerebras", messages=msgs,
                              temperature=0, max_tokens=1600),
        ):
            try:
                resp = attempt()
                raw = (resp.choices[0].message.content or "").strip()
                m = re.search(r"\{.*\}", raw, re.S)
                data = json.loads(m.group(0)) if m else {}
                if isinstance(data, dict) and any(
                    k in data for k in ("entities", "relationships", "decisions", "observations")):
                    return data
            except Exception as e:
                log.debug(f"memory ingest extract attempt failed: {e}")
        return {}
