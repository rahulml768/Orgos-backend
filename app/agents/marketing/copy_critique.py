"""Copy critique for every content agent: what a draft claims without a source, and the
rewrite that fixes it before anyone sees it."""

from __future__ import annotations

import re

from app.core.logger import get_logger
from app.services.content.claim_checks import invented_in_rewrite

log = get_logger(__name__)


class CopyCritiqueMixin:
    """Part of ContentBaseAgent: critique, refine and the checks they run."""

    # A stand-in for a fact, not a fact. Bracketed slots, TBD, XXX and the word placeholder
    # are typographic conventions rather than domain vocabulary, so recognising them needs
    # no knowledge of what the value is meant to contain.
    _PLACEHOLDER_RE = re.compile(
        r"^\s*(?:[\[\{<(].*[\]\}>)]|tbd|tba|n/?a|xx+|\?+|"
        r"(?:the\s+)?(?:client|company|customer|brand)(?:'s)?\s*name)\s*$",
        re.I,
    )

    @classmethod
    def _is_placeholder(cls, value: str) -> bool:
        """True when a required argument was filled with a slot instead of a fact.

        A required-argument check only asks whether something was passed. Asked for a case
        study with no client on file, the model satisfied it with
        "[PLACEHOLDER - Trailer Manufacturer Name]" and the refusal path never ran - so
        instead of stopping to ask, it wrote three thousand words inventing that company's
        history, its dealer network, its USDA certifications and its 24-hour parts
        shipping. A placeholder is the model telling us it does not know; taking it as an
        answer is how "I need the facts" turns into a fabricated company profile.
        """
        v = " ".join((value or "").split())
        if not v:
            return True
        if cls._PLACEHOLDER_RE.match(v):
            return True
        return "placeholder" in v.lower()

    # Commercial specifics: the parts of a page a founder has to honour once it is live.
    # Money, quantities that read as plan limits, and countable social proof.
    _CLAIM_PATTERNS = (
        re.compile(r"[₹$€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?/\s?\w+)?"),
        re.compile(r"\b\d[\d,]*(?:\.\d+)?\s?(?:USD|INR|EUR|GBP)\b", re.I),
        re.compile(r"\b\d[\d,]*\s?(?:GB|TB|MB|seats?|users?|projects?|licen[cs]es?)\b", re.I),
        re.compile(r"\b\d[\d,]*[-\s]?(?:day|month|year|week)s?\b", re.I),
        re.compile(r"\b(?:thousands|hundreds|millions|dozens)\s+of\s+\w+", re.I),
        re.compile(r"\b\d[\d,]*(?:\.\d+)?\s?%", re.I),
        re.compile(r"\b24\s?/\s?7\b"),
    )

    @classmethod
    def unconfirmed_claims(cls, copy: str, *sources: str) -> list[str]:
        """Commercial specifics in generated copy that no source we read actually states.

        Asked to rewrite an existing pricing page, the page was fetched and its own words
        were in hand - "the Starter plan is free forever, no credit card" - and the draft
        that came back priced Starter at $19/mo with 5 GB of storage, 24/7 support and
        "thousands of teams". A founder is one click from publishing prices their product
        does not charge, and the prompt forbidding this had already been written twice.

        Instruction cannot be the only guard here, because the failure IS the model
        overriding it. What we can check is arithmetic: every commercial specific in the
        output either appears in something we read, or it is ours. The ones that are ours
        are returned so they can be labelled as proposals rather than published as fact.
        """
        haystack = " ".join(s or "" for s in sources)

        def _norm(t: str) -> str:
            return re.sub(r"[\s,]", "", (t or "").lower())

        hay = _norm(haystack)
        found, seen = [], set()
        for pat in cls._CLAIM_PATTERNS:
            for m in pat.finditer(copy or ""):
                token = m.group(0).strip()
                key = _norm(token)
                if not key or key in seen:
                    continue
                seen.add(key)
                if key not in hay:
                    found.append(token)
        return found

    def critique(self, copy: str, *, sources: str = "", channel: str = "") -> dict:
        """Is what I just wrote worth reading? Available to every agent that inherits this.

        Deliberately here rather than in ContentWriter. Fifteen agents inherit this base -
        eleven marketing, four sales - and every one of them can produce a post, an email or
        a page. A critic living in one of them would grade a fraction of what goes out, and
        the fraction it missed is the fraction nobody was watching.

        This is the IMPROVEMENT call: cheap to act on here, because the agent still has its
        research in context and can add the missing fact in the same turn. The publish gate
        in MarketingTick calls the same critic as ENFORCEMENT, for anything that reaches
        publication by another route - including copy a person pasted in.

        Returns the critique as a plain dict so it can go straight into a tool result and be
        read by the model that has to act on it. Never raises: a critic that cannot run must
        not cost the deliverable it was judging.
        """
        try:
            from app.services.content.content_critic import ContentCritic

            # The company's own name is what the substitution test needs: swap it for a
            # competitor's and see whether the post is still true.
            return ContentCritic().review(
                copy,
                sources=sources or self._company_profile_line() or "",
                company_name=self._company_name(),
                channel=channel,
            ).as_dict()
        except Exception as e:
            log.warning(f"content critique skipped: {e}")
            return {"score": None, "scorable": False, "publishable": False,
                    "findings": ["critic unavailable"], "fix": ""}

    #: Rewrites allowed per piece. Bounded for the usual reason - each round is a search plus
    #: a write plus a judgement - but mostly because an unbounded loop against a scorer is a
    #: machine for finding the scorer's blind spots, which is the failure content_quality
    #: already recorded ("it grades exactly what `humanize` is prompted to move").
    REFINE_ROUNDS = 2

    def refine(self, copy: str, *, sources: str = "", channel: str = "",
               topic: str = "", rounds: int | None = None, claims: bool = True) -> dict:
        """Critique it, go and LEARN the missing thing, rewrite, judge again.

        The loop goes through RESEARCH, and that is the whole design. "Score it, rewrite,
        score again" cannot work here: a piece scores badly because there was nothing to say,
        and asking the same model to say the same nothing more beautifully produces the same
        score - or worse, a higher one for the same emptiness, because craft is the part a
        rewriter genuinely can move. So each round takes the critic's `fix` - which is written
        to name the missing INFORMATION, not a style change - and goes looking for it before
        writing anything.

        Three guards, and the middle one matters most:

          * bounded rounds (REFINE_ROUNDS)
          * STOP IF THE SCORE DID NOT IMPROVE. A rewrite that does not raise the score added
            no information, and every further round is then pure gradient ascent on whatever
            the critic cannot see. This is the guard that separates this from the loop that
            broke ai_likeness.
          * no evidence, no rewrite. If the search comes back empty there is nothing to add,
            and rewriting anyway is exactly the laundering this exists to prevent.

        Returns the BEST version seen, not the last - a rewrite can be worse, and shipping the
        last one because it was last would be superstition. The trail is included so an
        approval can say why it is being asked.
        """
        best = (copy or "").strip()
        verdict = self.critique(best, sources=sources, channel=channel)
        trail = [{"round": 0, "score": verdict.get("score"),
                  "findings": verdict.get("findings"), "fix": verdict.get("fix")}]
        if verdict.get("publishable") or not verdict.get("scorable"):
            # Nothing to do, or nothing written yet - a brief is not a bad post and must not
            # be sent round a rewrite loop that will only make the brief prettier.
            return {"copy": best, "critique": verdict, "rounds": trail, "improved": False}

        best_score = verdict.get("score") or 0.0
        for n in range(1, (rounds or self.REFINE_ROUNDS) + 1):
            gap = str(verdict.get("fix") or "").strip()
            if not gap:
                trail.append({"round": n, "stopped": "critic named no specific gap"})
                break

            removes = [str(r) for r in (verdict.get("removes") or []) if str(r).strip()]
            if removes and not claims:
                # The caller's own claim check takes these out, reading more of what the company
                # has said than this critic does; a second removal here only cost a rewrite.
                trail.append({"round": n, "stopped": "unsupported claims are left to the claim check"})
                break
            if removes:
                # Claims the sources do not contain come OUT, and taking a claim out needs
                # no new information. This used to go looking for evidence first and stop
                # when there was none - which is exactly the case where the post was
                # invented from nothing - so the draft the critic had just called
                # unpublishable went on to the founder unchanged.
                evidence = sources
                rewritten = self._rewrite_without(best, removes, sources=sources,
                                                  channel=channel)
            else:
                evidence = self._evidence_for(gap, topic=topic)
                if not evidence:
                    trail.append({"round": n, "stopped": "no evidence found for the gap",
                                  "gap": gap})
                    break
                rewritten = self._rewrite_with(best, gap=gap, evidence=evidence,
                                               channel=channel)
            if not rewritten:
                trail.append({"round": n, "stopped": "rewrite returned nothing"})
                break

            invented = invented_in_rewrite(best, rewritten, (sources + "\n" + evidence))
            if invented:
                trail.append({"round": n, "stopped": "rewrite invented proof we do not have",
                              "invented": invented, "gap": gap})
                break

            fresh = self.critique(rewritten, sources=(sources + "\n" + evidence).strip(),
                                  channel=channel)
            score = fresh.get("score") or 0.0
            trail.append({"round": n, "score": score, "gap": gap,
                          "findings": fresh.get("findings"), "fix": fresh.get("fix")})

            if score > best_score:
                best, best_score, verdict = rewritten, score, fresh
            if score <= (trail[n - 1].get("score") or 0.0):
                trail[-1]["stopped"] = ("score did not improve - the rewrite added no "
                                        "information, so further rounds would only be "
                                        "chasing the scorer")
                break
            if fresh.get("publishable"):
                break

        return {"copy": best, "critique": verdict, "rounds": trail,
                "improved": best_score > (trail[0].get("score") or 0.0)}

    def improve_before_showing(self, copy: str, *, channel: str = "",
                               topic: str = "", rounds: int = 1, claims: bool = True) -> str:
        """Put copy through the critic on its way to the founder.

        `refine` was written, tested and then never called from anywhere in the product.
        The critic it wraps DOES run - but only at the unattended publish gate in
        MarketingTick, which decides whether a queued post may go out by itself. Copy
        handed to the founder in chat passed no judgement at all, so the one path a person
        actually reads was the one nothing was watching. That is how a post the founder
        called unreadable reached them with nothing having flagged it.

        One round by default, not the usual two: a platform adaptation runs this per post,
        and the second round earns much less than the first (the loop stops itself as soon
        as a rewrite fails to raise the score). Returns the best version seen - never worse
        than what came in, and never raises: a critic that cannot run must not cost the
        deliverable it was judging.
        """
        text = (copy or "").strip()
        if not text:
            return copy
        try:
            # What the company has said about itself, whole - the same the claim check reads. Judged
            # against the one-line profile, the critic called "no credit card required" and "you
            # review the tasks before they are final" invented, both on the site, and had them cut.
            try:
                sources = str(self.claim_sources() or "") if hasattr(self, "claim_sources") else ""
            except Exception:
                sources = ""
            out = self.refine(text, sources=sources, channel=channel, topic=topic, rounds=rounds,
                              **({} if claims else {"claims": False}))
        except Exception as e:
            log.warning(f"improve_before_showing skipped: {e}")
            return copy
        better = (out.get("copy") or "").strip()
        if better and better != text:
            log.info(f"content improved before showing ({channel or 'copy'}): "
                     f"{out.get('rounds')}")
        return better or copy

    def _evidence_for(self, gap: str, *, topic: str = "") -> str:
        """Go and find the thing the critic said was missing.

        Our own material first: the gap is usually something the company already knows and
        the writer simply was not given - a number from a past deliverable, what actually
        happened in an incident. The web is the fallback, not the default, because a fact
        about us is not on the web and a fact from the web is not about us.
        """
        parts: list[str] = []
        try:
            recalled = self._extra_llm_context(f"{gap} {topic}".strip())
            if recalled:
                parts.append(recalled)
        except Exception as e:
            log.debug(f"refine recall skipped: {e}")
        if not parts:
            try:
                found = self._search_web(f"{topic} {gap}".strip(), max_results=3)
                if found:
                    parts.append(found)
            except Exception as e:
                log.debug(f"refine search skipped: {e}")
        return "\n".join(parts).strip()

    def _rewrite_without(self, copy: str, spans: list[str], *, sources: str,
                         channel: str) -> str:
        """Take out what the sources do not support, and say nothing in its place.

        Returns "" unless every span is really gone - a rewrite that kept the claim, or
        reworded it into the same claim, has fixed nothing, and the loop treats "" as
        'nothing to ship'.
        """
        try:
            data = self._llm_json_ctx(
                "This post states as fact things our sources do not contain. Rewrite it "
                "WITHOUT them.\n\n"
                "TAKE OUT (and do not say the same thing in other words):\n"
                + "\n".join(f'- "{s}"' for s in spans[:6]) + "\n\n"
                f"WHAT OUR SOURCES SAY (the only facts you may use):\n"
                f"{(sources or '')[:3000]}\n\n"
                f"THE POST:\n{copy[:4000]}\n\n"
                "RULES:\n"
                "- Keep the post's point and everything the sources support, in its own "
                "voice.\n"
                "- Close the gap by saying what the sources do say, plainly, or by being "
                "shorter. Do not put another claim where the removed one was.\n"
                "- A closing ask must be something the reader can do from the post itself - "
                "a link that is in the sources, or a question they can answer here. If there "
                "is none, end without an ask.\n"
                f"- Same channel ({channel or 'social'}); not longer than the original.\n"
                'Return JSON: {"copy": str}',
                max_tokens=1200, recall_query="what the company does",
                critique_copy=False, writing=True)
            out = str((data or {}).get("copy") or "").strip()
        except Exception as e:
            log.warning(f"refine removal failed: {e}")
            return ""
        low = " ".join(out.lower().split())
        if any(" ".join(s.lower().split())[:60] in low for s in spans):
            return ""
        return out

    def _rewrite_with(self, copy: str, *, gap: str, evidence: str, channel: str) -> str:
        """Rewrite to ADD the missing information - explicitly not to polish.

        Said out loud in the instruction because the model's reflex on "improve this" is to
        adjust rhythm and swap adjectives, which is the one change guaranteed not to help and
        the one the critic is built to ignore.
        """
        try:
            data = self._llm_json_ctx(
                "Rewrite this post so it carries the missing information named below.\n\n"
                f"WHAT IS MISSING: {gap}\n\n"
                f"WHAT WE NOW KNOW (use only what is here - inventing a fact is worse than "
                f"leaving the gap):\n{evidence[:4000]}\n\n"
                f"THE POST:\n{copy[:4000]}\n\n"
                "RULES:\n"
                "- ADD the information. Do NOT merely rephrase: rhythm, adjectives and a "
                "punchier opening are not what is missing here and will not help.\n"
                "- Keep what already worked. This is an edit, not a fresh draft.\n"
                "- Every specific you add must be traceable to WHAT WE NOW KNOW. If it is "
                "not in there, you do not know it.\n"
                # REMOVING IS AN EDIT TOO. When the critic caught an invented story its fix
                # read "remove it", and this prompt answered with its only move - ADD - by
                # pasting the brand's own sentences in where the story had been, so one post
                # came back saying "AI Organization OS" four times in stitched slogans.
                "- When WHAT IS MISSING says to remove something, the edit is removing it. "
                "Close the gap in the post's own voice, from its own point.\n"
                "- Weave information in; never paste lines from WHAT WE NOW KNOW as they "
                "stand, and never say a thing the post already says. A slogan repeated is "
                "not information.\n"
                f"- Same channel and length as the original ({channel or 'social'}).\n"
                "Return JSON: {\"copy\": str, \"added\": str (one line: what information you "
                "added and where it came from)}",
                max_tokens=1400, writing=True,
                # What is looked up is the GAP, not this instruction. With no query given
                # the first eighty characters of the prompt were the query, so memory and
                # the web were searched for "Rewrite this post so it carries the missing
                # inform" - and whatever that returned sat in the writer's context.
                recall_query=gap[:80],
                # And the rewrite is not sent back through the critic by the generic
                # wiring: `refine` scores it itself on the next line of its loop. Left on,
                # every rewrite opened a critic loop of its own, inside the one it was in.
                critique_copy=False,
            )
            return str((data or {}).get("copy") or "").strip()
        except Exception as e:
            log.warning(f"refine rewrite failed: {e}")
            return ""

    def _founder_supplied(self, value: str) -> bool:
        """Did the founder actually say this, or did we fill it in for them?

        Tool arguments arrive the same way whether a person typed them or the model chose
        them, and treating both as instructions is how a request becomes a different
        request. "Optimize the homepage" produced the keyword "data analytics platform" from
        the brand name; "write a landing page for nucleoanalytics.com" produced the offer
        "free 30-day trial" and the audience "BI pros" the same way, and a digital marketing
        agency got a dashboard-product page. What the founder wrote is a decision to build
        on; what we chose is an assumption to check against the evidence first.
        """
        v = " ".join((value or "").lower().split())
        if not v:
            return False
        task = " ".join(str(getattr(self, "_task", "") or "").lower().split())
        return v in task

    #: Keys whose value is prose a person will READ. Taken from what the tools actually
    #: ask the model for, not guessed: `summary`, `status`, `platform`, `owner` and the
    #: rest are labels and internal fields, and putting a label through a writing critic
    #: would be nonsense. `reply` is Quinn's community_reply draft — same gate as a post.
    _COPY_KEYS = frozenset({"copy", "body", "content", "headline", "subject",
                            "caption", "post", "subhead", "script", "reply"})

    #: Below this it is a label, a fragment or an empty field, not a piece of writing.
    _COPY_MIN_CHARS = 25

    #: Bounded per call. A queue of twelve posts must not become twelve critic loops
    #: on one tool call; the first few are what the founder reads first anyway.
    _COPY_MAX_FIELDS = 4

    def _improve_copy_fields(self, data, *, topic: str = "", _budget: list | None = None,
                             claims: bool = True):
        """Run the critic over the prose in a tool's result, wherever it sits.

        Wired HERE, at the one call every content tool already goes through, rather than
        at each tool. Fifteen agents inherit this base and there are over a hundred of
        those call sites; three of them were wired by hand first, which is precisely the
        mistake `critique`'s own docstring warns about - "a critic living in one of them
        would grade a fraction of what goes out, and the fraction it missed is the
        fraction nobody was watching."

        Walks the structure because copy is nested differently everywhere: posts[].copy,
        emails[].body, a bare headline. The key names decide what is prose; a length floor
        keeps labels out; a per-call budget keeps a twelve-slot queue from becoming twelve
        critic loops.

        Skipped for work commissioned for someone else's brand (include_company_context
        False) - the critic judges copy against WHO WE ARE, and that is the wrong yardstick
        for a page being written for another company.
        """
        budget = _budget if _budget is not None else [self._COPY_MAX_FIELDS]
        if budget[0] <= 0:
            return data
        if isinstance(data, list):
            return [self._improve_copy_fields(v, topic=topic, _budget=budget, claims=claims) for v in data]
        if not isinstance(data, dict):
            return data

        channel = str(data.get("platform") or data.get("channel") or "").strip()
        out = {}
        for k, v in data.items():
            if isinstance(v, (dict, list)):
                out[k] = self._improve_copy_fields(v, topic=topic, _budget=budget, claims=claims)
            elif (isinstance(v, str) and k in self._COPY_KEYS
                    and len(v.strip()) >= self._COPY_MIN_CHARS and budget[0] > 0):
                budget[0] -= 1
                out[k] = self.improve_before_showing(v, channel=channel, topic=topic,
                                                     **({} if claims else {"claims": False}))
            else:
                out[k] = v
        return out
