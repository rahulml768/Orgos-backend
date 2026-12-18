"""The quality gate every long piece goes through: write, check in code and with one
audit, auto-prompt only on failure, finish (docs/content-quality-gate.md)."""

from __future__ import annotations

import math
import re

from app.core.logger import get_logger
from app.services.content.claim_checks import (bracket_notes, fabricated_proof,
                                               unsourced_billing, unsourced_claims)
from app.services.content.word_count import count_words

log = get_logger(__name__)


class QualityGateMixin:
    """Part of ContentBaseAgent: the one gate for articles, case studies and paragraphs."""

    def _editor_company_names(self, sources: str) -> list[str]:
        """Companies a piece can make claims about: ours, and a client's from its CLIENT
        block ("Title: NCA Excavating | Local ..." -> "NCA Excavating", and its first word
        "NCA", which is how articles tend to refer back to it)."""
        names: list[str] = []
        try:
            ours = (self._company_name() or "").strip()
            if ours:
                names.append(ours)
        except Exception:
            pass
        m = re.search(r"(?m)^Title:\s*([^|\-–—\n]+)", sources or "")
        if m and m.group(1).strip():
            client = m.group(1).strip()
            names.append(client)
            first = client.split()[0]
            if len(first) >= 3 and first.lower() not in {"the", "local", "best"}:
                names.append(first)
        return list(dict.fromkeys(names))

    @staticmethod
    def _missing_keywords(text: str, keywords: list) -> list[str]:
        """Keywords not in the text, compared the way a search engine would: case- and
        hyphen-insensitive ("tear-down" and "tear‑down" are one word), reading past a
        small word between its words (editorial.keyword_counts)."""
        from app.services.content import editorial
        counts = editorial.keyword_counts(text, [k for k in keywords if str(k).strip()])
        return [k for k, n in counts.items() if not n]

    @staticmethod
    def _strip_rule_lines(text: str) -> str:
        """No horizontal rules. A rule between every section is a generator's habit,
        not a publisher's: told not to, the model still put eleven into one article,
        and a rewrite put them back into a draft that had none. Headings already divide
        the page."""
        if not text:
            return text
        text = re.sub(r"(?m)^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*(?:\n|$)", "", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    @staticmethod
    def _strip_em_dashes(text: str) -> str:
        """Remove the em/en dash CHARACTER deterministically - it is the clearest AI tell.
        A numeric range keeps a hyphen (2020-2021); everywhere else the dash was standing
        in for a comma or a full stop, so that is what it becomes. Cleans up the doubled
        punctuation that a blind swap would leave behind."""
        if not text:
            return text
        # Look-alike hyphens become the plain one. A model writes "tear‑down" with a
        # NON-BREAKING hyphen (U+2011) - 33 of them in one article - and that is not the
        # same text as the keyword "tear-down": search, copy-paste and every keyword check
        # read it as a different word.
        text = text.replace("‑", "-").replace("‐", "-").replace("­", "")
        if "—" not in text and "–" not in text:
            return text
        # numeric range: 2020—2021, 10–20  -> hyphen
        text = re.sub(r"(?<=\d)\s*[—–]\s*(?=\d)", "-", text)
        # a list set off by a PAIR of dashes -> brackets. Turned into commas it ran into
        # the sentence around it: "point solutions, copy generators, SEO tools, each with
        # its own login" reads as one list that never ends.
        text = re.sub(r"\s*[—–]\s*([^—–.!?\n]*,[^—–.!?\n]*?)\s*[—–]\s*", r" (\1) ", text)
        # A pair around a phrase with no comma in it is an aside - commas, not colons.
        # Left to the single-dash rule below, "Each detail - from permits to budget -
        # acts" became "Each detail: from permits to budget: acts".
        text = re.sub(r"\s*[—–]\s*([^—–.!?\n,]{2,}?)\s*[—–]\s*", r", \1, ", text)
        # a dash already sitting next to sentence punctuation: drop it, keep the mark
        text = re.sub(r"\s*[—–]\s*([.,;:!?])", r"\1", text)
        text = re.sub(r"([.,;:!?])\s*[—–]\s*", r"\1 ", text)
        # A single dash that opens an explanation or a list is a colon, not a comma. As a
        # comma it broke the sentence: "into real departments, marketing, sales, and soon
        # HR" reads as a list of four things, one of them "real departments". Only a dash
        # before a joining word ("fast - but costly") is a comma.
        text = re.sub(
            r"\s*[—–]\s*(?=(?:but|and|or|so|yet|which|while|because|though|although|"
            r"whereas|then)\b)", ", ", text, flags=re.I)
        text = re.sub(r"\s*[—–]\s*", ": ", text)
        # tidy artefacts a blind swap can leave: ", ," / doubled spaces / space-before-comma
        text = re.sub(r",\s*,", ",", text)
        text = re.sub(r"\s+,", ",", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        return text

    _LESSON_TYPE = "writing_lessons"

    _AUDIT_COPY = (
        "You check copy before a client publishes it. Report ONLY:\n"
        # Read as "the client's", our own articles went unchecked: one said our product sends
        # clients automatic review reminders, which nothing on our site says it does.
        "1. client_claim - anything said about the company the copy is for - ours, or the "
        "client company named in a CLIENT block - (what it offers, what its product does or "
        "includes, where it works, how its crew works, who runs it, prices, timelines, "
        "security, guarantees) that the material does not support.\n"
        "2. invented_specific - a figure, price, duration, percentage, or a named law, "
        "agency, programme or person that appears in no source.\n"
        "3. brief - a requirement of the brief the copy breaks (title, format, ending). "
        "Keyword counts and length are counted in code: never report them.\n"
        "4. grammar - a sentence fragment (no subject or no main verb), a run-on or comma "
        "splice, a subject-verb or tense error, a wrong word, or two sentences with no "
        "transition where the second does not follow from the first. Sentences of four "
        "words or fewer are found in code; do not report them.\n"
        "5. fluff - a sentence that adds nothing (restates, pads, sets up the next line), "
        "hype and overstatement the material does not back, a line built to sound clever "
        "(a metaphor or paradox where a plain statement would say it), or a product fact "
        "the copy has already stated.\n"
        # The structural patterns of generated prose (after blader/humanizer and
        # Wikipedia's "Signs of AI writing"), as principles: its word lists and examples
        # are left out - every list missed the next stock line.
        "6. staging - a sentence that performs importance instead of stating a fact: a "
        "contrast set up only to add weight, a closing line that restates its paragraph, a "
        "run-up before the point, a question asked only to answer it, a list of three where "
        "the material gives fewer things, significance or expert backing the material does "
        "not give, or a line about the article instead of its subject. One such sentence is "
        "a finding; a plain statement of a fact never is.\n"
        "Do NOT flag general practical advice an experienced professional in this trade "
        "would give - giving it is the copy's job. Do not flag taste or tone beyond the "
        "kinds listed. Quote the exact words from the copy.\n"
        "Return JSON {\"issues\": [{\"type\": str, \"quote\": str, \"why\": str}]} - an "
        "empty list when there is nothing to report."
    )

    _COACH = (
        "You improve prompts. A writer produced the copy below from the brief, and checks "
        "found the listed problems. Write the instruction the writer should get for its "
        "next attempt so that none of them recurs. Choose mode \"edit\" when the copy is "
        "mostly right - running over the word limit, passive sentences, keyword counts, "
        "repetition, grammar, choppy fragments, fluff and single claims are always edits "
        "(a redraft brings new problems with it). Choose \"redraft\" only when the structure or angle is "
        "wrong or the copy is far too short. Be specific: name "
        "each problem with its quote, say exactly what to do instead, and restate the rules "
        "that must be kept. Never ask for facts that are not in the material. Then give one "
        "general lesson for future pieces, with no client names or facts in it.\n"
        "Return JSON {\"diagnosis\": str, \"mode\": \"edit\"|\"redraft\", \"prompt\": str, "
        "\"lesson\": str}."
    )

    _REVISE = (
        "You are the writer, revising your own copy. Follow the INSTRUCTIONS exactly: change "
        "what they ask and keep everything else - headings, facts, voice, length. Never add "
        "a fact, figure, name or claim that is not in the MATERIAL. Every sentence stays a "
        "complete thought that flows from the one before it; never break one into short "
        "fragments. Output ONLY the full revised copy in markdown."
    )

    @staticmethod
    def _unfence(text: str) -> str:
        return re.sub(r"^```(?:markdown|md|json)?\s*|\s*```$", "", text or "").strip()

    def _prose_json(self, system: str, user: str, *, max_tokens: int = 6000,
                    providers: list[str] | None = None, temperature: float = 0.4) -> dict:
        """A JSON answer from the prose model; {} when none parses. Without deliberation:
        DeepSeek spent 12,000 tokens thinking over an article's audit and returned nothing."""
        import json as _json
        from app.services.content.prose_model import prose_complete
        raw = self._unfence(prose_complete([{"role": "system", "content": system},
                                            {"role": "user", "content": user}],
                                           temperature=temperature, max_tokens=max_tokens,
                                           providers=providers, thinking=False))
        i, j = raw.find("{"), raw.rfind("}")
        try:
            data = _json.loads(raw[i:j + 1]) if i >= 0 and j > i else {}
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _editorial_json(self, system: str, user: str, *, max_tokens: int = 6000) -> dict:
        from app.services.content.prose_model import EDITOR_PROVIDERS
        return self._prose_json(system, user, max_tokens=max_tokens, providers=EDITOR_PROVIDERS)

    def _request_text(self) -> str:
        job = getattr(self, "_job", None)
        return getattr(job, "request", "") or getattr(self, "_task", "") or ""

    def _writing_lessons(self, hint: str) -> list[str]:
        """Lessons earlier failed drafts taught, recalled for this company."""
        try:
            rows = self._memory.search_by_type(self.company_id, hint, self._LESSON_TYPE, limit=3)
        except Exception:
            return []
        return [str(r.get("content") or "").strip()[:240] for r in rows or []
                if str(r.get("content") or "").strip()]

    def _save_writing_lesson(self, lesson: str) -> None:
        lesson = " ".join((lesson or "").split())[:240]
        if not lesson:
            return
        try:
            self._memory.save(company_id=self.company_id, memory_type=self._LESSON_TYPE,
                              title="Writing lesson", content=lesson,
                              source=f"agent:{self.node.get('role')}",
                              department_id=self._dept_id)
        except Exception as e:
            log.debug(f"writing lesson not saved: {e}")

    _AUDIT_VOICE = (
        "7. voice - a sentence that breaks a rule of the VOICE GUIDE below. Say which "
        "rule in 'why'.\n")

    def _voice_guide(self) -> str:
        """Our brand voice guide, for checking our own copy; "" when none is on file or
        the piece is for a client - a client's article is written in the client's voice,
        and our guide is not its rulebook."""
        try:
            if self._task_targets_foreign_site():
                return ""
            from app.services.company import brand_voice
            return brand_voice.text(self._memory, self.company_id)
        except Exception:
            return ""

    def _brand_dictionary(self) -> dict:
        """Our spellings and avoided words, for our own copy; {} for a client's."""
        try:
            if self._task_targets_foreign_site():
                return {}
            from app.services.company import brand_dictionary
            return brand_dictionary.load(self._memory, self.company_id)
        except Exception:
            return {}

    def _brand_spelling(self, text: str) -> str:
        """`text` with our names spelled as we spell them. Put right in place, not sent back: the
        spelling is a fact on file, and a round of rewriting for it would change everything else."""
        dictionary = self._brand_dictionary()
        if not dictionary.get("canonical_terms"):
            return text
        from app.services.company.brand_dictionary import respell
        out, fixed = respell(text, dictionary)
        if fixed:
            log.info(f"brand spelling put right: {', '.join(fixed[:6])}")
        return out

    # ONE READ, ONE QUESTION. A Agentra draft at the warm draft temperature scored 18% on
    # ZeroGPT with about ten sentences that did not parse ("Lead follow-up tolerates fine
    # to tune before it is fit for use."); LanguageTool passed them - grammatical-looking
    # word salad - and the seven-part audit missed them among its other questions. The
    # detector rewards what is unpredictable, and a broken sentence is unpredictable, so
    # a low score can hide copy nobody should publish. This read asks only that.
    _SENSE_CHECK = (
        "You proofread web copy before it is published. List every sentence a careful "
        "native reader would stumble on: it does not parse, a word is wrong, missing or "
        "doubled, you cannot tell what it means without guessing, or it is built "
        "backwards - its subject and point pushed behind a long opening clause in a way "
        "no writer would say it. A plain, short or unusual sentence that makes sense is "
        "fine - do not list style. Quote each sentence exactly as written.\nReturn JSON: "
        "{\"unclear\": [str]} - an empty list when every sentence reads clearly.")

    def _unclear_sentences(self, text: str) -> list[str] | None:
        """Sentences that do not make sense, quoted from `text`; None when the read did
        not run - an unavailable check is not a clean one."""
        data = self._editorial_json(self._SENSE_CHECK, text, max_tokens=3000)
        found = data.get("unclear") if isinstance(data, dict) else None
        if not isinstance(found, list):
            return None
        body = " ".join(text.split())
        return [q for q in (" ".join(str(s).split()) for s in found) if q and q in body][:12]

    def _our_facts(self) -> str:
        """What our company has said about itself, for checking copy of ours; "" for a client's."""
        if not hasattr(self, "claim_sources") or self._task_targets_foreign_site():
            return ""
        try:
            return str(self.claim_sources() or "")
        except Exception as e:
            log.debug(f"our facts unavailable: {e}")
            return ""

    def _audit_copy(self, text: str, request: str, sources: str) -> tuple[str, list[str]]:
        """(status, issues) from one focused audit call. A quote that is not in the copy
        is the auditor's own invention and is dropped. The brand voice is checked in the
        same call when the copy is ours and a guide is on file."""
        guide = self._voice_guide()
        # Our own facts first. Cut at 30,000 characters, the material began with the playbook and the
        # site's facts after it never reached the audit: an article told readers our product follows
        # "standard SaaS security practices", and the audit passed it.
        facts = self._our_facts()
        material = (f"{facts}\n\n{sources}" if facts else sources)[:30000]
        data = self._editorial_json(
            self._AUDIT_COPY + (self._AUDIT_VOICE if guide else ""),
            f"BRIEF:\n{request}\n\nMATERIAL:\n{material}\n\n"
            + (f"VOICE GUIDE:\n{guide}\n\n" if guide else "") + f"COPY:\n{text}",
            max_tokens=6000)
        found = data.get("issues") if isinstance(data, dict) else None
        if not isinstance(found, list):
            return "unavailable", []

        def plain(s: str) -> str:
            return " ".join(re.sub(r"[*_#`>]", "", s or "").split()).lower()

        body, issues = plain(text), []
        for item in found:
            if not isinstance(item, dict):
                continue
            quote = " ".join(str(item.get("quote") or "").split())
            kind = str(item.get("type") or "issue").replace("_", " ")
            if kind != "brief" and (not quote or plain(quote) not in body):
                continue
            issues.append(f'{kind}: "{quote[:160]}" - {str(item.get("why") or "")[:200]}')
        return ("needs_revision" if issues else "reviewed"), issues

    #: In an article of ours: the most product features it names, and the most of its body - in words,
    #: before the FAQ and the close - that paragraphs about the product may take. Told "a fifth of the
    #: article at most", one named twelve features, with the plan and its price, across four sections.
    #: Counted by sections instead, a draft whose three product paragraphs were 15% of it was sent back
    #: three times and never passed.
    _ARTICLE_FEATURES = 4
    _ARTICLE_PRODUCT_SHARE = 0.25

    @staticmethod
    def _named_features(text: str, features: list[str]) -> list[str]:
        """The features from `features` that `text` names as a name - capitalised as the company
        writes it, so "project management" in a sentence is not the feature "Project Management"."""
        out: list[str] = []
        for name in features:
            stem = name.strip()
            stem = stem[:-1] if len(stem) > 3 and stem.endswith("s") else stem
            if stem and re.search(r"(?<![\w-])" + re.escape(stem) + r"s?(?![\w-])", text or "") and name not in out:
                out.append(name)
        return out

    #: An answer that says its own source is silent: "specific security details are not listed on the site".
    _UNANSWERED = re.compile(
        r"\b(?:(?:is|are)\s+not\s+(?:listed|stated|specified|published|disclosed|mentioned|detailed|documented)"
        r"|(?:does|do)\s+not\s+(?:list|state|specify|publish|disclose|mention|detail|document))\b", re.I)

    @classmethod
    def _unanswered_faq(cls, text: str) -> list[str]:
        """FAQ questions whose answer admits the material does not answer them. Told to ask only what the
        material answers, a writer still asked about security twice and answered "it follows typical SaaS
        security conventions" - a claim no source makes, after saying no source makes it."""
        faq = re.search(r"(?mi)^#{2,3}\s+(?:frequently asked questions|faqs?)\b.*$", text or "")
        if not faq:
            return []
        out = []
        for block in re.split(r"(?m)^(?=###\s)", text[faq.end():]):
            question, _, answer = block.partition("\n")
            if question.startswith("###") and cls._UNANSWERED.search(answer):
                out.append(f'Cut the FAQ question "{question.lstrip("#").strip()[:100]}": its answer says the '
                           "material does not answer it, and anything said beyond that is a claim nobody made.")
        return out

    @staticmethod
    def _faq_not_questions(text: str) -> list[str]:
        """FAQ headings that are not questions: one shipped as "What the platform was built for
        responsibilities", a question nobody could ask."""
        faq = re.search(r"(?mi)^#{2,3}\s+(?:frequently asked questions|faqs?)\b.*$", text or "")
        if not faq:
            return []
        after = text[faq.end():]
        end = re.search(r"(?m)^##\s", after)
        heads = re.findall(r"(?m)^###\s+(.+?)\s*$", after[:end.start()] if end else after)
        return [f'FAQ heading "{h[:100]}" is not a question - write it as the question a reader '
                "would ask, ending in a question mark." for h in heads if not h.rstrip("*_ ").endswith(("?", "？", "؟"))]

    def _our_article_faults(self, text: str) -> list[str]:
        """What an article of ours gets wrong about our place in it, as fixes: the features it names
        past the limit, its share of the body past the limit, and a missing close. Counted,
        because the brief already says "a fifth of the article at most" and a draft read past it."""
        if not hasattr(self, "product_features") or self._task_targets_foreign_site():
            return []
        try:
            from app.services.content import founder_voice
            told = founder_voice.as_source(self.company_id)
            material = str(self.claim_sources() or "")
            features = self.product_features(material.replace(told, "") if told else material)
            ours = (self._company_name() or "").strip()
        except Exception as e:
            log.debug(f"product share not counted: {e}")
            return []
        names = [n for n in features if n.strip()]
        out: list[str] = []
        # Both counted before the FAQ, where questions about the product are answered by naming it: a
        # pricing answer listing the plan's inclusions held an article back for three rounds.
        faq = re.search(r"(?mi)^#{2,3}\s+(?:frequently asked questions|faqs?)\b", text or "")
        body = (text or "")[:faq.start()] if faq else (text or "")
        named = self._named_features(body, names)
        if len(named) > self._ARTICLE_FEATURES:
            out.append(f"The article names {len(named)} of our product's features before its FAQ: "
                       f"{', '.join(named)}. Keep the {self._ARTICLE_FEATURES} or fewer that carry its point and "
                       "cut the rest whole - no list of them; the rest of the article is advice that stands on "
                       "its own.")
        paras = [p.strip() for p in re.split(r"\n\s*\n", re.sub(r"(?m)^#.*$", "", body)) if p.strip()]
        words = sum(len(p.split()) for p in paras) or 1
        ours_paras = [p for p in paras if (ours and ours in p) or self._named_features(p, names)]
        share = sum(len(p.split()) for p in ours_paras) / words
        if words > 300 and share > self._ARTICLE_PRODUCT_SHARE:
            out.append(f"Paragraphs about our product are {share:.0%} of the article before the FAQ, past a "
                       f"{self._ARTICLE_PRODUCT_SHARE:.0%} share. Keep it where it is the natural answer and make "
                       "the others advice a reader can use without it: "
                       + " | ".join(f'"{p[:90]}"' for p in ours_paras[:5]))
        # Told "a short close with one call to action", a draft ended on its last FAQ answer.
        tail = (text or "")[-600:]
        if ours and ours not in tail and not re.search(r"https?://|\b[\w-]+\.[a-z]{2,}\b", tail):
            out.append(f"The article ends without its close. After the FAQ, add one short paragraph that says "
                       f"what to do next, with one call to action to {ours}.")
        return out

    def _check_copy(self, text: str, *, request: str, sources: str, keywords: list,
                    floor: int | None, expect_faq: bool = False, ceiling: int | None = None,
                    keyword_min: dict | None = None):
        """Everything code can decide, plus one audit call - and a real detector's score
        when one is configured (the local estimate is only reported, never acted on)."""
        from app.services.content import editorial, invariants
        from app.services.content.draft_loop import Check
        blocking = list(editorial.constraints(text, request, floor, ceiling))
        missing = self._missing_keywords(text, keywords)
        blocking += [f'Keyword missing: "{k}" - use it once, in a sentence where it fits.'
                     for k in missing]
        counts = editorial.keyword_counts(text, list(keyword_min or {}))
        blocking += [f'Keyword "{k}" is used {counts[k]} time(s); use it at least {n} times, '
                     "each in a sentence where it fits naturally."
                     for k, n in (keyword_min or {}).items() if k not in missing and counts[k] < n]
        passive = editorial.passive_sentences(text)
        sentences = max(1, sum(len(editorial._sentences(u)) for u in editorial.prose_units(text)))
        if len(passive) > max(2, math.ceil(sentences * editorial.PASSIVE_LIMIT)):
            blocking.append(
                f"Passive voice in {len(passive)} of {sentences} sentences - rewrite these in "
                "the active voice (say who does it): "
                + " | ".join(f'"{p[:100]}"' for p in passive[:8]))
        choppy = editorial.fragments(text)
        if choppy:
            blocking.append(
                f"Choppy fragments of {editorial.FRAGMENT_WORDS} words or fewer - join each "
                "into the sentence before or after it with a natural transition, so every "
                "sentence is a complete thought: " + " | ".join(f'"{s[:80]}"' for s in choppy[:10]))
        # No detector here: each check round would pay for a scan and feed a whole-copy
        # revision. The finished copy gets one detector pass instead (_detector_pass).
        names =[n for n in self._editor_company_names(sources) if n]
        repetition = editorial.review(text, keywords=keywords, names=names)
        repeats, advisory = editorial.issues(repetition)
        blocking += repeats
        invented = (unsourced_claims(text, sources) + fabricated_proof(text, sources)
                    + unsourced_billing(text, sources))
        blocking += [f"Not in any source - remove it or make it general: {c}" for c in invented]
        if expect_faq:   # an article; a case study is about the product by design
            blocking += (self._our_article_faults(text) + self._unanswered_faq(text)
                         + self._faq_not_questions(text))
        # "[PLACEHOLDER - needs a real figure]" is the marker left on purpose where a fact
        # is missing - blocking it would push a fix round to invent the figure. It is
        # counted in the report instead. Any other bracketed note is the writer's own.
        blocking += [f'Note left in the copy: "{n[:120]}" - write that part as article text '
                     "or cut it." for n in bracket_notes(text)
                     if not n.upper().startswith("[PLACEHOLDER")]
        unknown = invariants.unknown_names(text, sources)
        blocking += [f'Name found in no source: "{n}" - remove it or make the sentence '
                     "general." for n in unknown[:6]]
        from app.services.company.brand_dictionary import avoided
        blocking += avoided(text, self._brand_dictionary())
        if expect_faq and not re.search(r"(?mi)^#{2,3}\s+(?:frequently asked questions|faqs?)\b",
                                        text):
            advisory.append("There is no FAQ section; the brief asks for one.")
        unclear = self._unclear_sentences(text) or []
        blocking += [f'Unclear sentence: "{s[:160]}" - rewrite it so it says plainly what it '
                     "means, keeping its facts." for s in unclear]
        audit, audit_issues = self._audit_copy(text, request, sources)
        return Check(tuple(blocking + audit_issues), tuple(advisory), audit,
                     {"repetition": repetition.as_dict(), "keywords_missing": missing,
                      "unsourced": invented, "unknown_names": unknown,
                      "keyword_counts": counts, "passive": len(passive),
                      "sentences": sentences})

    #: Rewrite rounds after the first score. Each round is one paid scan.
    _DETECTOR_ROUNDS = 2
    #: Measured: the flagged-sentence rewrite at 1.0 took a draft from 38% to 9%.
    _REWRITE_TEMPERATURE = 1.0

    # THE TRADE-OFF, MEASURED ON THE ZEROGPT API. "A build different from the sentences
    # around it": 38->9%, 76->22%, 97->6%, one 73->52% - and some sentences come out
    # inverted ("Through the air and onto adjacent properties, dust travels."). Asked to
    # vary builds only the way people do and read naturally aloud: 66->54%, 68->49%.
    # Asked for plain subject-first order: 66->62%, 68->64%. The detector reads
    # predictability, so the variation that lowers it is the variation that costs
    # polish. The founder chose the score; this is the first version.
    _REWRITE_FLAGGED = (
        "You edit a published web article. Each numbered sentence below was flagged as "
        "reading machine-written. Rewrite each one so it says the same thing the way a "
        "person who does this work would put it: a concrete detail from the article in "
        "place of a general statement, and a build different from the sentences around it. "
        "Keep every fact, name and keyword phrase exactly; add no new fact, figure or claim; "
        "keep any markdown as it is. Plain declarative statements, no contractions, no "
        "questions. Each rewrite is a complete sentence of at least five words, in natural "
        "word order, that flows from the sentence before it - never a clipped fragment, and "
        "never the subject and verb swapped or a clause pushed to the front to sound "
        "different.\n"
        "Return JSON: {\"rewrites\": [{\"n\": int, \"text\": str}]} with one "
        "entry per sentence.")

    def _detector_pass(self, text: str, keywords: list) -> tuple[str, dict]:
        """(copy, detector report). With a real detector configured (ZeroGPT, GPTZero... -
        never the local estimate), the finished copy is scored; over the ceiling, only the
        sentences it flags are rewritten and the copy is scored again, at most
        _DETECTOR_ROUNDS times. The lowest-scoring version is kept.

        Measured on ZeroGPT with one NCA Excavating brief: a DeepSeek draft at 38% went to
        9% with its 20 flagged sentences rewritten, every fact and keyword intact. Scoring
        inside each check round instead paid for a scan per round and fed a whole-copy
        revision, which undid what it fixed. Here a clean first score is the only scan."""
        from app.core.config import AI_DETECTOR_PROVIDER
        from app.services.content.content_quality import AI_MAXIMUM
        report: dict = {"detector_scans": 0, "detector_scores": []}
        self.__dict__.pop("_rewrites_applied", None)
        if not AI_DETECTOR_PROVIDER:
            return text, report
        from app.services.content.ai_detector import flagged_sentences
        best, best_score, current = text, None, text
        for round_ in range(self._DETECTOR_ROUNDS + 1):
            score = self._quality.score(current)
            if not score.verified:
                break
            report["detector_scans"] += 1
            report["detector_scores"].append(score.score)
            if best_score is None or score.score < best_score:
                best, best_score = current, score.score
            if (score.score <= AI_MAXIMUM and score.sections_clear) or round_ == self._DETECTOR_ROUNDS:
                break
            flags = [f for f in flagged_sentences(current) if not f.lstrip().startswith("#")]
            rewritten = self._rewrite_flagged(current, flags, keywords) if flags else ""
            if not rewritten:
                break
            current = rewritten
        return self._undo_unclear_rewrites(best) if best != text else best, report

    def _undo_unclear_rewrites(self, text: str) -> str:
        """`text` with each rewritten sentence that reads badly in place put back as it was. Each
        rewrite is checked alone first; read in its paragraph, "There is the path of watching
        specialists plan..." still went out."""
        pairs = self.__dict__.pop("_rewrites_applied", [])
        if not pairs:
            return text
        unclear = set(self._unclear_sentences(text) or [])
        for old, repl in reversed(pairs):
            if repl in unclear and repl in text:
                text = text.replace(repl, old, 1)
        return text

    def _rewrite_flagged(self, text: str, flags: list[str], keywords: list) -> str:
        """The copy with the flagged sentences rewritten, each one kept only if it adds no
        fact and spends no keyword; "" when none could be placed."""
        from app.services.content.prose_model import ARTICLE_PROVIDERS
        data = self._prose_json(
            self._REWRITE_FLAGGED,
            "ARTICLE (context):\n" + text + "\n\nSENTENCES TO REWRITE:\n"
            + "\n".join(f"{i}. {s}" for i, s in enumerate(flags, 1)),
            max_tokens=8000, providers=ARTICLE_PROVIDERS, temperature=self._REWRITE_TEMPERATURE)
        proposed = []
        for item in data.get("rewrites") or []:
            if not isinstance(item, dict):
                continue
            try:
                old = flags[int(item.get("n")) - 1]
            except (TypeError, ValueError, IndexError):
                continue
            repl = self._strip_em_dashes(" ".join(str(item.get("text") or "").split()))
            if repl:
                proposed.append((old, repl))
        # A rewrite that lowers the score by not making sense is not kept: the detector
        # rewards the unpredictable, and a broken sentence is the most unpredictable of all.
        unclear = set(self._unclear_sentences("\n".join(r for _, r in proposed)) or [])
        new, applied, skipped = text, 0, []
        for old, repl in proposed:
            if repl in unclear:
                skipped.append(f"it does not read clearly: {repl[:80]}")
                continue
            # The detector returns sentences with their whitespace collapsed.
            m = re.search(r"\s+".join(re.escape(w) for w in old.split()), new)
            if not m:
                continue
            candidate = new[:m.start()] + repl + new[m.end():]
            # Each sentence on its own: one rewrite that invents a fact is skipped, the
            # other forty-seven are not - the whole set was once thrown out for one.
            reason = self._rewrite_refused(new, candidate, keywords)
            if reason:
                skipped.append(reason)
                continue
            new, applied = candidate, applied + 1
            self.__dict__.setdefault("_rewrites_applied", []).append((m.group(0), repl))
        if skipped:
            log.info(f"flagged-sentence rewrites skipped: {len(skipped)} ({skipped[0]})")
        if not applied:
            return ""
        grammar = self._quality.grammar_check(new)
        if grammar.get("status") == "verified":
            corrected = grammar.get("corrected") or new
            new = corrected if not self._rewrite_refused(new, corrected, keywords) else new
        return new

    @staticmethod
    def _rewrite_refused(current: str, candidate: str, keywords: list) -> str:
        """Why an edit of finished copy cannot stand, or "": refuse_edit's rules, no new
        choppy fragment, and no keyword used fewer times - the brief's minimum uses were
        met before this pass."""
        from app.services.content.editorial import fragments, keyword_counts, refuse_edit
        reason = refuse_edit(current, candidate, keywords)
        if reason:
            return reason
        # Sentences are rewritten here, never headings: a heading is the article's outline.
        heads = lambda s: re.findall(r"(?m)^#{1,6}\s.*$", s)
        if heads(candidate) != heads(current):
            return "it changes a heading"
        if len(fragments(candidate)) > len(fragments(current)):
            return "it breaks a sentence into a fragment"
        # The main checks ran before this pass, so a repetition it creates would ship
        # unseen: "Write this list down before looking at software. Writing this list
        # down before looking at software shows..." came out of one rewrite.
        from app.services.content.editorial import issues, review
        if len(issues(review(candidate, keywords=keywords))[0]) > \
                len(issues(review(current, keywords=keywords))[0]):
            return "it repeats a phrase or sentence already in the copy"
        before, after = keyword_counts(current, keywords), keyword_counts(candidate, keywords)
        fewer = [k for k in keywords or [] if after[k] < before[k]]
        return f"it used {', '.join(fewer[:4])} fewer times" if fewer else ""

    def _coach_prompt(self, brief: str, text: str, check) -> dict:
        # A judgment, like the audit, so on the editor's chain: it diagnoses and instructs, and the
        # writer's model does the rewriting.
        return self._editorial_json(
            self._COACH,
            f"BRIEF THE WRITER HAD:\n{brief}\n\nPROBLEMS (all must be fixed):\n"
            + "\n".join(f"- {b}" for b in check.blocking)
            + ("\nALSO IMPROVE WHERE NATURAL:\n" + "\n".join(f"- {a}" for a in check.advisory)
               if check.advisory else "")
            + f"\n\nTHE COPY ({len(text.split())} words):\n{text}",
            max_tokens=8000)

    def _revise_copy(self, prompt: str, draft: str, brief: str, material: str,
                     keywords: list) -> str:
        """The draft edited to `prompt`; "" when the edit adds a fact, drops a keyword or
        comes back cut off."""
        from app.services.content.editorial import refuse_edit
        from app.services.content.prose_model import ARTICLE_PROVIDERS, prose_complete
        # The writer revising its own copy, on the model that wrote it: on the general prose chain a
        # weaker model was rewriting the stronger one's draft.
        out = self._unfence(prose_complete(
            [{"role": "system", "content": self._REVISE},
             {"role": "user", "content":
                 f"{brief}\n\nMATERIAL (the only source of facts):\n{material}"
                 f"\n\nINSTRUCTIONS:\n{prompt}\n\nTHE COPY TO REVISE:\n{draft}"}],
            temperature=0.5, max_tokens=16000, thinking=False, providers=ARTICLE_PROVIDERS))
        refused = refuse_edit(draft, out, keywords) if out else "empty reply"
        if refused:
            log.info(f"revision not used: {refused}")
            return ""
        return out

    def _quality_gate(self, draft: str = "", *, write=None, brief: str = "",
                      material: str = "", sources: str = "", keywords=(),
                      floor: int | None = None, request: str | None = None,
                      expect_faq: bool = False, normalize=None, ceiling: int | None = None,
                      keyword_min: dict | None = None, max_rounds: int = 3, extra_checks=()):
        """(final, report), or None when nothing was written. `write(extra)` drafts with an
        improved instruction; without it the given `draft` is checked and, on failure,
        edited - a redraft of a finished draft is an edit of it. Each of `extra_checks` takes a
        draft and returns more fixes that hold it back."""
        from dataclasses import replace
        from app.services.content import draft_loop
        request = self._request_text() if request is None else request
        keywords = list(keywords or [])
        norm = normalize or (lambda md: md)

        def write_step(extra: str) -> str:
            if write is not None:
                return norm(write(extra))
            if not extra:
                return norm(draft)
            return norm(self._revise_copy(extra, draft, brief, material, keywords))

        def check(md: str):
            found = self._check_copy(md, request=request, sources=sources, keywords=keywords,
                                     floor=floor, expect_faq=expect_faq, ceiling=ceiling,
                                     keyword_min=keyword_min)
            more = tuple(fault for extra in extra_checks for fault in (extra(md) or []))
            if more:
                found = replace(found, blocking=found.blocking + more)
            # Every round past the first is a paid rewrite: what sent the draft back is the cost's reason.
            log.info(f"quality check: {len(found.blocking)} to fix, audit {found.audit}: "
                     + " | ".join(b[:110] for b in found.blocking[:4]))
            return found

        # An edit adds no fact, so an article of ours is edited against our own facts alone: sent the
        # whole material each time, three edits cost more than the draft. A redraft still reads it all.
        edit_material = (self._our_facts() if expect_faq else "") or material
        loop = draft_loop.run(
            write=write_step, check=check,
            improve=lambda md, found: self._coach_prompt(brief or request, md, found),
            revise=lambda prompt, md: norm(
                self._revise_copy(prompt, md, brief, edit_material, keywords)),
            max_rounds=max_rounds)
        if not loop.text:
            return None
        if loop.rounds and loop.lesson:
            self._save_writing_lesson(loop.lesson)
        final = norm(self._strip_rule_lines(self._strip_em_dashes(loop.text)))
        grammar = self._quality.grammar_check(final)
        if grammar.get("status") == "verified":
            final = grammar.get("corrected") or final
        # Last, after every other rewrite: anything that writes prose after it would undo
        # it. The report's score is then read from the same cached scan, not a new one.
        final, detector = self._detector_pass(final, keywords)
        # Our names as we spell them; it changes a name's letters and nothing else, so it can come last.
        final = self._brand_spelling(final)
        report = self._gate_report(final, loop, grammar, keywords, floor, request, ceiling)
        report.update(detector)
        return final, report

    def _gate_report(self, final: str, loop, grammar: dict, keywords: list,
                     floor: int | None, request: str, ceiling: int | None = None) -> dict:
        from app.services.content import editorial
        check = loop.check
        measurement = self._quality.measure_final(final)
        missing = self._missing_keywords(final, keywords)
        placeholders = len(bracket_notes(final))
        word_count_met = not any(i.startswith("Length is")
                                 for i in editorial.constraints(final, request, floor, ceiling))
        status = ("unavailable" if check.audit == "unavailable"
                  else "needs_revision" if check.blocking else "reviewed")
        report = {
            **measurement,
            "final": final,
            "grammar_status": grammar.get("status"),
            "grammar_verified": grammar.get("status") == "verified",
            "grammar_issues_fixed": grammar.get("fixed", grammar.get("issues")),
            "spelling_flags": grammar.get("spelling_flags") or [],
            "unsourced_claims": check.details.get("unsourced") or [],
            "fabrication_clean": not check.details.get("unsourced"),
            "placeholders": placeholders, "keywords_missing": missing,
            "editorial_status": status, "editorial_issues": list(check.blocking),
            "repetition": check.details.get("repetition"),
            "word_count": count_words(final), "word_count_target": floor,
            "word_count_limit": ceiling, "word_count_met": word_count_met,
            "keyword_counts": editorial.keyword_counts(final, keywords),
            "passive_sentences": len(editorial.passive_sentences(final)),
            "prompt_rounds": loop.rounds, "improved_prompts": list(loop.prompts),
            "lesson": loop.lesson,
        }
        # The AI estimate is reported, never part of the pass: a low score is not quality.
        report["passed"] = bool(status == "reviewed" and report["grammar_verified"]
                                and not missing and not placeholders and word_count_met)
        return report

    @staticmethod
    def _quality_summary(report: dict | None) -> dict:
        """What a tool result says about the gate, for articles, case studies and
        proposals alike. `error` says when the gate did not run at all."""
        if not report:
            return {"passed": False, "error": "quality_gate_not_run"}
        keys = ("passed", "editorial_status", "editorial_issues", "grammar_verified",
                "grammar_issues_fixed", "fabrication_clean", "placeholders",
                "keywords_missing", "repetition", "prompt_rounds", "lesson",
                "ai_score_after", "ai_score_source", "ai_score_verified")
        return {k: report.get(k) for k in keys}

    def _check_and_publish(self, title: str, text: str, *, target_words: int | None = None,
                           sources: str | None = None, keywords: list | None = None) -> dict | None:
        """The gate for a finished draft (case study, proposal), then its .md. None when
        the text is too short to be worth checking."""
        if not text or len(text) < 200:
            return None
        src = sources if sources is not None else self._last_sources
        request = self._request_text()
        known = f"{src}\n{request}\n{getattr(self, '_task', '') or ''}"
        out = self._quality_gate(text, material=src, sources=known, keywords=keywords or [],
                                 floor=target_words, request=request)
        if out is None:
            return None
        final, report = out
        self._keep(self._files.write_doc(
            self.company_id, agent_role=self.node.get("role") or "",
            department_id=self._dept_id, title=title, markdown=final))
        return report
