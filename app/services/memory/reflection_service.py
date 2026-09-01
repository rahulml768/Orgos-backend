"""
Reflection - the step back that turns memory into understanding.

Recall answers "what did we say about X". Reflection answers the thing the founder, living
in the day-to-day, can't see for themselves: the PATTERN across it all. Periodically it
reads over the accumulated memory - recent conversations, the decisions made, the facts
tracked over time, the most-connected things in the graph - and synthesises a few genuine
insights ("this is the third ICP ask in two weeks - the real problem is positioning, not
the doc"), stores them, and makes them part of what Alex knows on every turn.

Grounded and rare, like every proactive thing here: an insight must be supported by the
material, never manufactured; already-known insights aren't repeated; and "nothing new
stands out" is a correct outcome. A fabricated pattern is worse than none.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

_INSIGHT_TYPE = "insight"


class ReflectionService:

    def __init__(self):
        from app.repositories.memory_repository import MemoryRepository
        from app.repositories.decision_repository import DecisionRepository
        from app.repositories.temporal_repository import TemporalRepository
        from app.repositories.graph_repository import GraphRepository
        self._memory = MemoryRepository()
        self._decisions = DecisionRepository()
        self._temporal = TemporalRepository()
        self._graph = GraphRepository()

    def reflect(self, company_id: str) -> dict:
        material = self._gather(company_id)
        if not material.strip():
            return {"insights": 0}
        known = [m.get("content", "") for m in
                 self._memory.get_by_type(company_id, _INSIGHT_TYPE, limit=8)]
        insights = self._synthesise(material, known)
        saved = 0
        for text in insights:
            text = (text or "").strip()
            if len(text) < 15:
                continue
            try:
                self._memory.save(company_id, _INSIGHT_TYPE, title="Insight",
                                  content=text, source="reflection")
                saved += 1
            except Exception as e:
                log.debug(f"insight save failed: {e}")
        if saved:
            log.info(f"reflection[{company_id[:8]}]: {saved} new insight(s)")
        return {"insights": saved}

    def recent_insights(self, company_id: str, limit: int = 4) -> list[str]:
        try:
            rows = self._memory.get_by_type(company_id, _INSIGHT_TYPE, limit=limit)
            return [r.get("content", "").strip() for r in rows if r.get("content")]
        except Exception:
            return []

    # ── internals ───────────────────────────────────────────────────────────────

    def _gather(self, company_id: str) -> str:
        parts: list[str] = []
        try:
            convos = self._memory.get_by_type(company_id, "ceo_conversation", limit=18)
            if convos:
                parts.append("RECENT CONVERSATIONS:\n" + "\n".join(
                    f"- {(c.get('content') or '')[:220]}" for c in convos))
        except Exception:
            pass
        try:
            decs = self._decisions.recent(company_id, limit=8)
            if decs:
                parts.append("DECISIONS MADE:\n" + "\n".join(
                    f"- {d.get('summary')}: {d.get('decision')}" for d in decs))
        except Exception:
            pass
        try:
            obs = self._temporal.recent(company_id, limit=14)
            if obs:
                parts.append("TRACKED OVER TIME:\n" + "\n".join(
                    f"- {o.get('subject')}: {o.get('detail')} ({str(o.get('observed_at'))[:10]})"
                    for o in obs))
        except Exception:
            pass
        try:
            # How Alex's OWN suggestions landed - the one thing here that is about him
            # rather than about the company. Everything else in this gather is material
            # he could reflect on forever without learning anything about his own
            # judgement: what he proposed, and what the founder did with it, was recorded
            # nowhere until now. This is where "they keep saying no to X, and here is what
            # they say instead" can finally come from.
            from app.repositories.suggestion_repository import SuggestionRepository
            repo = SuggestionRepository()
            rej, acc = repo.rejected(company_id, limit=12), repo.accepted(company_id, limit=12)
            if rej or acc:
                lines = [f"- TURNED DOWN: {(r.get('suggestion') or '')[:180]}"
                         + (f" (they said: {(r.get('outcome_note') or '')[:140]})"
                            if r.get("outcome_note") else "")
                         for r in rej]
                lines += [f"- TAKEN UP: {(a.get('suggestion') or '')[:180]}" for a in acc]
                parts.append(
                    "HOW MY OWN SUGGESTIONS LANDED (what did they say yes and no to, and "
                    "what does that say about what they actually want from me):\n"
                    + "\n".join(lines))
        except Exception:
            pass
        try:
            # The most-connected / most-mentioned entities - where attention has gone.
            hot = (self._graph._db.table("graph_entities")
                   .select("name, type, mention_count")
                   .eq("company_id", company_id)
                   .order("mention_count", desc=True).limit(10).execute().data or [])
            if hot:
                parts.append("MOST-REFERENCED THINGS:\n" + "\n".join(
                    f"- {h.get('name')} ({h.get('type')}, x{h.get('mention_count')})" for h in hot))
        except Exception:
            pass
        return "\n\n".join(parts)

    def _synthesise(self, material: str, known: list[str]) -> list[str]:
        from app.agents.ceo.agent import _llm_call, GROQ_MODEL
        known_block = ("\n\nALREADY KNOWN (do NOT repeat these):\n"
                       + "\n".join(f"- {k[:180]}" for k in known)) if known else ""
        sys_p = (
            "You are Alex, a company's chief of staff, stepping back to reflect. Below is a "
            "cross-section of the company's memory. Find the PATTERNS the founder - buried in "
            "the day-to-day - probably can't see: a request that keeps coming back in different "
            "words (and what the real underlying problem is), a theme quietly recurring, work "
            "that keeps stalling, a goal drifting while the daily asks point elsewhere, a "
            "meaningful connection across it all.\n"
            "STRICT: every insight must be genuinely supported by the material - quote or point "
            "to the evidence. Never manufacture a pattern from thin evidence; a single instance "
            "is a coincidence, not a signal. Return AT MOST 3, only the ones that genuinely "
            "matter, each one sentence stating the pattern AND the 'so what'. If nothing new "
            "genuinely stands out, return an empty list - that is the right answer most of the "
            "time.\n"
            'Return ONLY JSON: {"insights": ["...", "..."]}'
        )
        for attempt in (
            lambda: _llm_call(False, model=GROQ_MODEL, temperature=0.2, max_tokens=500,
                              messages=[{"role": "system", "content": sys_p},
                                        {"role": "user", "content": material[:6000] + known_block}]),
            lambda: _llm_call(True, provider_override="cerebras", temperature=0.2, max_tokens=1200,
                              messages=[{"role": "system", "content": sys_p},
                                        {"role": "user", "content": material[:6000] + known_block}]),
        ):
            try:
                import json, re
                resp = attempt()
                raw = (resp.choices[0].message.content or "").strip()
                m = re.search(r"\{.*\}", raw, re.S)
                data = json.loads(m.group(0)) if m else {}
                if isinstance(data, dict) and "insights" in data:
                    return [str(x) for x in (data.get("insights") or []) if str(x).strip()][:3]
            except Exception as e:
                log.debug(f"reflection synthesise attempt failed: {e}")
        return []
