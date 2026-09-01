"""
Signal watch - look at the watched entities and notice what moved.

The company's agents could always research anything, but only when someone asked. That
makes the system reactive by construction: the founder has to already suspect something
happened before anyone checks. A watch inverts it - the looking happens on a schedule
and the finding comes to them.

What counts as a signal is NOT enumerated here. A fixed list (funding, hiring, launch)
would decide in advance what matters, and the useful signal is usually the one nobody
thought to list - a pricing page rewrite, a key person leaving, a quiet market exit.
Instead each watch carries `watch_for` in the watcher's own words, and the model judges
relevance against that. An empty sweep is a normal, honest result; nothing is invented
to fill the report.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor

from app.core.logger import get_logger

log = get_logger(__name__)

_MAX_ENTITIES_PER_SWEEP = 12
_SWEEP_WORKERS = 4

# How far back still counts as "moved". A month is wide enough that a weekly sweep
# never misses an event, and narrow enough that background history stays out.
_WINDOW = "month"


class SignalWatchService:

    def __init__(self):
        from app.repositories.watch_repository import WatchRepository, SignalRepository
        from app.services.memory.contextual_search import ContextualSearch
        self._watches = WatchRepository()
        self._signals = SignalRepository()
        self._search = ContextualSearch()

    # ── Public ────────────────────────────────────────────────────────────────

    def sweep(self, company_id: str, *, limit: int = _MAX_ENTITIES_PER_SWEEP) -> dict:
        """Check the watches that are due and store anything new.

        Returns counts only - the caller decides how to present findings, and reading
        them back through `unsurfaced` keeps one path for "what is new".
        """
        due = self._watches.due_for_check(company_id, limit=limit)
        if not due:
            return {"checked": 0, "new_signals": 0}

        # Entities are independent, and each sweep is mostly network wait.
        with ThreadPoolExecutor(max_workers=min(len(due), _SWEEP_WORKERS)) as ex:
            results = list(ex.map(lambda w: self._sweep_one(company_id, w), due))

        return {"checked": len(due), "new_signals": sum(results)}

    def check_now(self, company_id: str, entity_name: str) -> list[dict]:
        """Sweep ONE entity immediately and return what was found, for an agent that
        cannot wait for the scheduled pass."""
        rows = [w for w in self._watches.list_for(company_id)
                if (w.get("entity_name") or "").lower() == entity_name.strip().lower()]
        if not rows:
            return []
        self._sweep_one(company_id, rows[0])
        return self._signals.recent(company_id, entity_name=rows[0]["entity_name"], limit=10)

    # ── Internals ─────────────────────────────────────────────────────────────

    def _sweep_one(self, company_id: str, watch: dict) -> int:
        name = watch.get("entity_name") or ""
        if not name:
            return 0
        try:
            findings = self._research(company_id, name, watch.get("entity_type") or "company")
            if not findings.strip():
                self._watches.mark_checked(watch["id"])
                return 0
            # What we already told them about this entity. Passed to the extractor so a
            # reworded version of yesterday's headline is recognised as the same event -
            # the DB's unique(headline) only catches character-identical repeats, and the
            # model never phrases the same story the same way twice.
            known = [s.get("headline") or "" for s in
                     self._signals.recent(company_id, entity_name=name, limit=25)]
            signals = self._extract(name, watch.get("watch_for") or "", findings, known)
            saved = self._signals.record_many(company_id, watch["id"], signals)
            self._watches.mark_checked(watch["id"])
            if saved:
                log.info(f"signal watch: {name} → {saved} new")
            return saved
        except Exception as e:
            log.warning(f"sweep failed for '{name}': {str(e)[:140]}")
            # Still stamp it, so one entity that always errors cannot starve the queue
            # by staying permanently "due" and crowding out every other watch.
            self._watches.mark_checked(watch["id"])
            return 0

    def _research(self, company_id: str, name: str, entity_type: str) -> str:
        """Look the entity up as a named thing (factual mode - a proper noun does not
        want the company's own profile terms bolted on), inside a recent window.

        The window is the whole point of a watch: we are asking what MOVED, not what is
        true. Without it the strongest match for a company name is its encyclopedia page,
        and the sweep dutifully reports a funding round from three years ago as news.
        """
        queries = [f"{name} news", f"{name} announcement update"]
        if entity_type == "company":
            queries.append(f"{name} funding hiring product launch")
        out = []
        for q in queries[:3]:
            try:
                res = self._search.search(company_id, q, max_results=3,
                                          factual=True, recency=_WINDOW)
                if res.get("results"):
                    out.append(str(res["results"]))
            except Exception as e:
                log.debug(f"watch search failed [{q}]: {str(e)[:80]}")
        return "\n\n".join(out)

    def _extract(self, name: str, watch_for: str, findings: str,
                 known: list[str] | None = None) -> list[dict]:
        """Judge which of the raw results are genuinely new, notable movements."""
        from app.agents.base import llm

        why = watch_for.strip() or "anything that would change how we approach them"
        already = ""
        if known:
            listed = "\n".join(f"- {h}" for h in known[:25] if h)
            already = (
                "\nWE HAVE ALREADY REPORTED THESE, so they are no longer news:\n"
                f"{listed}\n"
                "Judge by the EVENT, not the wording - if a result describes something in "
                "this list using different words, it is the same event and must be left "
                "out. Only a genuinely new development belongs in your answer.\n"
            )
        prompt = (
            f"Below are live web results about '{name}'.\n\n"
            f"We are watching them for: {why}\n"
            f"{already}\n"
            "Identify only genuine, concrete MOVEMENTS - something that HAPPENED or "
            "CHANGED RECENTLY. Judge each against what we are watching for, and drop "
            "anything that does not bear on it.\n"
            "RECENCY IS PART OF WHAT MAKES IT A SIGNAL. We are asking what moved, not "
            "what is true about them. Background and history - how they were founded, a "
            "past funding round, what they have always sold, encyclopedia-style summaries "
            "- are not movements no matter how significant they were at the time. If a "
            "result describes something that plainly happened long ago, leave it out.\n"
            "Exclude too: generic descriptions of what they do, undated evergreen "
            "marketing copy, directory listings, and anything you cannot point to a "
            "source for.\n"
            "If nothing in the results is a real, recent movement, return an empty list - "
            "that is the correct answer far more often than not, and inventing a plausible "
            "event is worse than reporting none.\n"
            "Never state a date, amount or name that is not present in the results.\n\n"
            f"RESULTS:\n{findings[:6000]}\n\n"
            'Return ONLY valid JSON: {"signals": [{"headline": "...", "detail": "...", '
            '"signal_type": "...", "source_url": "..."}]}'
        )
        try:
            resp = llm(
                [{"role": "system",
                  "content": "You detect real events in web results. Return only valid JSON, no markdown."},
                 {"role": "user", "content": prompt}],
                None, 0.1, max_tokens=900,
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
            return (json.loads(raw).get("signals") or [])[:8]
        except Exception as e:
            log.warning(f"signal extraction failed for '{name}': {str(e)[:120]}")
            return []
