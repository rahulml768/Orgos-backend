"""Who this company competes with - asked, never guessed.

The Brand Strategist refuses to name a competitor nobody researched, which made the system
honest and left it ignorant: a founder who never typed a rival at signup gets an empty
competitor matrix, and every writer positions against nothing.

There are two ways that gap is allowed to close. The founder telling us, and the sourced
search in `marketing_setup.discover` (see `record_discovered`) - which finds companies by
their own sites and the job they do, never names from memory, and only fills an empty list.
They know. The real rival of a Chandigarh agency is the agency across the road, not
whoever ranks for "best digital marketing agency india" - so a name we searched for would
be a plausible-looking wrong answer, and a plausible-looking wrong answer in the brand
profile is the bug this whole path exists to remove, not a lesser version of it.

So: the question is recorded in `open_questions`, which is what puts it in front of them -
it rides in Alex's context every turn and in the daily digest until it is answered - and
answering it is wired straight through to the crawl (see `record_from_answer`), so a reply
becomes research rather than a polite acknowledgement.

If they answer "I don't know", the answer is nothing. An empty competitor list is a true
statement about what we know, and the writers behave correctly on it - they position on
what the company actually is. Filling it in ourselves would trade a known gap for an
unknown error.
"""

from __future__ import annotations

import threading
from urllib.parse import urlsplit

from app.core.logger import get_logger
from app.repositories.company_repository import CompanyRepository
from app.repositories.open_question_repository import OpenQuestionRepository
from app.repositories.search_config_repository import SearchConfigRepository

log = get_logger(__name__)

#: How many names are worth carrying from one answer. The brand profile positions against
#: a handful; a list of twelve is a market map nobody reads and twelve crawls nobody asked
#: for.
MAX_COMPETITORS = 5

#: One question per company, forever - the unique index on (company_id, subject_kind,
#: subject_id) makes asking twice impossible rather than merely unlikely.
SUBJECT_KIND = "competitors"

ASK_TEXT = (
    "Who are your 2-3 biggest competitors? Give me their names (or sites) and I'll "
    "research their positioning and pricing, so the messaging we write is actually "
    "differentiated instead of generic."
)


class CompetitorIntake:
    """The ask, the answer, and the research the answer triggers."""

    def __init__(self) -> None:
        self._companies = CompanyRepository()
        self._cfg = SearchConfigRepository()
        self._questions = OpenQuestionRepository()

    # ── the ask ───────────────────────────────────────────────────────────────

    def ask_for_competitors(self, company_id: str) -> dict:
        """Record the question. Recording IS the asking: Alex reads open questions into
        his context every turn and raises them himself, so there is no separate delivery
        to build or to keep in sync with whichever channel the founder is on."""
        if self._known_competitors(company_id):
            return {"asked": False, "reason": "already on file"}
        row = self._questions.ask(
            company_id, ASK_TEXT,
            subject_kind=SUBJECT_KIND, subject_id=company_id,
            subject_label="competitors",
        )
        if row:
            log.info(f"competitors[{company_id[:8]}]: asked the founder who they compete with")
            return {"asked": True}
        # `ask` returns None on the duplicate index too - already asked, which is the state
        # we want, not a failure.
        return {"asked": False, "reason": "already asked"}

    # ── the answer ────────────────────────────────────────────────────────────

    def record_from_answer(self, company_id: str, answer: str) -> dict:
        """Turn a founder's reply into researched competitors.

        Wired to `resolve_open_question` rather than left to the model to follow up on: an
        answer that only closes the question leaves the list as empty as before, so nothing
        is crawled and the brand profile still positions against nobody.
        """
        names = self._extract_names(answer)
        if not names:
            # They replied and named nobody - "not sure", "we don't really have any". That
            # is an answer, and the correct thing to do with it is nothing.
            return {"recorded": 0, "reason": "no names in the answer"}
        self.record(company_id, names)
        return {"recorded": len(names), "names": names}

    def record(self, company_id: str, names: list[str]) -> None:
        """Save the names and research them in the background.

        Background because the caller is holding a chat turn the founder is watching, and
        several crawls plus a strategy regeneration is a minute of work.
        """
        fresh = self._merge_into_config(company_id, names)
        if not fresh:
            return
        threading.Thread(
            target=self._research_and_restrategise,
            args=(company_id, fresh), daemon=True,
        ).start()

    # ── what research found, when the founder has named nobody ────────────────

    def record_discovered(self, company_id: str, candidates: list[dict]) -> list[str]:
        """Put the competitors research found on file - only when none are there yet.

        Not a guess, which is what the module docstring rules out: only
        `marketing_setup.discover` calls this, and everything it returns is a company's own
        site, found by searching for the job this product does for its buyer, with a sentence
        quoted from that page. They go on file as domains, so the list shows where each one
        came from, and the founder can remove any in a click.

        A founder who named competitors is never overridden. The question asked at signup is
        closed with what was found - leaving it open would have Alex asking for a list he is
        already showing. A later reply naming others still adds them the usual way. The first
        three are researched, as named ones are at signup, and the strategy rebuilt on them.
        """
        if self._known_competitors(company_id):
            return []
        domains: list[str] = []
        for c in candidates or []:
            url = str((c or {}).get("url") or "")
            host = (urlsplit(url if "://" in url else f"https://{url}").hostname or "").lower()
            host = host.removeprefix("www.")
            if host and host not in domains:
                domains.append(host)
        fresh = self._merge_into_config(company_id, domains[:MAX_COMPETITORS])
        if not fresh:
            return []
        log.info(f"competitors[{company_id[:8]}]: put {len(fresh)} found by research on file")
        for q in self._questions.unanswered(company_id, limit=20):
            if q.get("subject_kind") == SUBJECT_KIND:
                self._questions.answer(q["id"], company_id,
                                       "Found by research (not named by the founder): "
                                       + ", ".join(fresh))
        threading.Thread(target=self._research_and_restrategise,
                         args=(company_id, fresh[:3]), daemon=True).start()
        return fresh

    # ── the sweep: workspaces that were never asked ───────────────────────────

    def run_for_all_companies(self) -> dict:
        """Ask any company that has no competitors on file and no question outstanding.

        Cheap by construction - two reads per company, no model call, no search - and it
        closes itself: once a company has been asked, the unique index means this does
        nothing for it ever again.
        """
        totals = {"asked": 0, "skipped": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"competitor intake: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                r = self.ask_for_competitors(cid)
            except Exception as e:
                log.warning(f"competitor ask failed for {cid}: {e}")
                continue
            totals["asked" if r.get("asked") else "skipped"] += 1
        return totals

    # ── internals ─────────────────────────────────────────────────────────────

    def _known_competitors(self, company_id: str) -> list:
        cfg = self._cfg.get(company_id) or {}
        return [c for c in (cfg.get("competitors") or []) if str(c).strip()]

    @staticmethod
    def _extract_names(answer: str) -> list[str]:
        """Competitor names out of a sentence a person typed.

        Splitting on commas would be close, and wrong often enough to matter: replies come
        as "Mindra aur paperline", "we mostly lose to X", "no idea honestly". The last of
        those must produce nothing rather than a competitor called 'no idea'.
        """
        text = (answer or "").strip()
        if not text:
            return []
        from app.agents.intent_router import IntentRouter

        prompt = (
            "A founder was asked who their competitors are. Their reply:\n\n"
            f"{text[:1500]}\n\n"
            "Extract ONLY the competitor company names they actually named, as written. "
            "If they named none - they said they do not know, have none, or the reply is "
            "about something else - return an empty list. Never infer a competitor they "
            "did not name.\n"
            'Return JSON: {"competitors": [str]}'
        )
        try:
            data = IntentRouter._llm_json(prompt, max_tokens=300) or {}
        except Exception as e:
            log.warning(f"competitor name extraction failed: {e}")
            return []
        names, seen = [], set()
        for raw in data.get("competitors") or []:
            name = str(raw).strip()[:120]
            key = name.lower()
            if name and key not in seen:
                seen.add(key)
                names.append(name)
        return names[:MAX_COMPETITORS]

    def _merge_into_config(self, company_id: str, names: list[str]) -> list[str]:
        """Add to the list without disturbing what is there. Returns the names that were
        actually new, since only those need researching."""
        existing = self._known_competitors(company_id)
        known = {str(c).strip().lower() for c in existing}
        fresh = [n for n in names if n.strip() and n.strip().lower() not in known]
        if not fresh:
            return []
        self._cfg.upsert(company_id, {"competitors": existing + fresh})
        try:
            from app.agents.ceo.agent import _invalidate_profile
            _invalidate_profile(company_id)
        except Exception:
            pass
        return fresh

    @staticmethod
    def _research_and_restrategise(company_id: str, names: list[str]) -> None:
        """Crawl each name, then rebuild the strategy from what the crawls found.

        The regeneration is the point. Saving competitors without it leaves the brand
        profile exactly as empty as it was - the founder answers, agrees something
        happened, and every writer goes on positioning against nothing.
        """
        try:
            from app.agents.ceo.agent import CeoAgent
            agent = CeoAgent(company_id)
        except Exception as e:
            log.warning(f"competitor research could not start for {company_id[:8]}: {e}")
            return

        researched = []
        for name in names:
            try:
                result, _ = agent._analyze_competitor({"name": name})
                if result.get("success"):
                    researched.append(name)
                else:
                    log.info(f"competitors[{company_id[:8]}]: '{name}' not researched - "
                             f"{result.get('error')}")
            except Exception as e:
                log.warning(f"competitor research failed for '{name}': {e}")

        if not researched:
            return
        try:
            from app.services.company.onboarding_service import OnboardingService
            # force=True: a profile already exists (onboarding wrote one with no rivals in
            # it), and without the force this returns 'already set' and the new research
            # never reaches the writers.
            OnboardingService._ensure_brand_strategy(
                company_id, competitors=researched, force=True)
            log.info(f"competitors[{company_id[:8]}]: strategy rebuilt against {researched}")
        except Exception as e:
            log.warning(f"strategy rebuild failed for {company_id[:8]}: {e}")


def ask_for_competitors(company_id: str) -> dict:
    """Module-level shorthand for the onboarding kickoff."""
    return CompetitorIntake().ask_for_competitors(company_id)
