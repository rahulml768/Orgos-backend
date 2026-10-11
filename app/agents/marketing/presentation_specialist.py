"""Morgan - Presentation Specialist.

Writes the deck, then has it laid out slide by slide (app/services/content/slide_deck.py)
in the company's own colours and type: PNG previews in the chat, a PDF, and an editable
PPTX. Google Slides too when connected; saves its presentation ID + share link after each
external deck is created or updated.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)

_SLIDE_PLATFORM_RE = re.compile(r"slide[_-]?\d", re.I)
_SLIDE_COUNT_RE = re.compile(r"\b(\d+)\s*(?:[-–—]\s*)?slides?\b", re.I)
_DECK_FACT_RULES = (
    "FACTUAL RULES FOR SLIDE COPY: The assigned task's explicit factual constraints and "
    "the supplied source evidence take precedence over brand positioning, memory, and "
    "earlier generated outlines. An earlier draft is not a source. Describe our company "
    "from its stored profile and supplied facts; never apply our category or brand "
    "instructions to a competitor. Competitor statements must be supported by the "
    "provided source evidence and retain their source URLs. Do not infer that a "
    "competitor lacks departments, execution, channels, or features merely because a "
    "summary emphasizes something else. Prices, plan names, integration counts, sign-ups, "
    "customers, outcomes, and launch dates require an explicit verified source; omit "
    "unsupported specifics or label them unverified. Do not invent pricing tiers or "
    "metrics. Label suggested content themes, rollout schedules, targets and tactics "
    "as Proposed unless the supplied evidence says they are approved or implemented. "
    "A proposed future action must never read as current product behavior."
)
#: Slides one deck is planned and drawn with. A longer ask is planned to this length and
#: the reply says so, rather than the planner's JSON being cut off mid-slide.
_MAX_SLIDES = 15


class PresentationSpecialist(ContentBaseAgent):

    ROLE = "presentation_specialist"
    _EVIDENCE_CHARS = 22000

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        self._external_presentations: list[dict] = []
        self._generated_assets: list[dict] = []
        self._deck_title = "Presentation"
        self._deck_pptx: bytes | None = None
        self._presentation_context = ""
        self._team_record = ""
        self._left_out: list[str] = []

    def run(self, task: str, context: str = "") -> dict:
        self._external_presentations = []
        self._generated_assets = []
        self._deck_pptx = None
        self._presentation_context = context or ""
        self._team_record = ""
        self._left_out = []
        self._deck_title = "Marketing Plan" if "marketing plan" in task.lower() else "Presentation"
        result = super().run(task, context)
        self._build_deck(task, result.get("output") or "")
        self._export_local_pdf(task, result)
        if self._left_out:
            result["left_off_slides"] = list(self._left_out)
            result["output"] = (result.get("output") or "").rstrip() + (
                "\n\nLeft off the slides because nothing on record supports them: "
                + "; ".join(f'"{line}"' for line in self._left_out[:6])
                + (f" and {len(self._left_out) - 6} more" if len(self._left_out) > 6 else "")
                + "."
            )
        if self._generated_assets:
            result["assets"] = list(self._generated_assets)
        if self._external_presentations:
            result["presentations"] = list(self._external_presentations)
            lines = []
            for p in self._external_presentations:
                verb = "Updated" if p.get("edited") else "Created"
                link = p.get("link") or ""
                lines.append(f"- {verb} **{p.get('title', 'Presentation')}**")
                if p.get("resource_id"):
                    lines.append(f"  - ID: `{p['resource_id']}`")
                if link:
                    lines.append(f"  - [Open in Google Slides]({link})")
            if lines:
                result["output"] = (result.get("output") or "").rstrip() + (
                    "\n\n**Presentation:**\n" + "\n".join(lines)
                )
        slide_n = self._slide_asset_count()
        if slide_n and "slide preview" not in (result.get("output") or "").lower():
            result["output"] = (result.get("output") or "").rstrip() + (
                f"\n\n**Slide deck:** {slide_n} slides are ready - "
                "scroll down to browse the deck preview."
            )
        return result

    @staticmethod
    def _requested_slide_count(task: str) -> int | None:
        match = _SLIDE_COUNT_RE.search(task)
        return min(int(match.group(1)), _MAX_SLIDES) if match and int(match.group(1)) else None

    def _export_local_pdf(self, task: str, result: dict) -> None:
        """Publish the rendered slides as a PDF, with the editable PPTX in the same report."""
        from app.services.content.presentation_pdf import export_presentation_pdf

        def named(ext: str) -> str | None:
            found = re.search(
                r"(?:^|[\s`'\"(])([A-Za-z0-9][A-Za-z0-9_.-]{0,120}\." + ext
                + r")(?=$|[\s`'\"),.;])", task, re.I,
            )
            return found.group(1) if found else None

        filename = named("pdf") or "presentation.pdf"
        assets = [a for a in self._generated_assets
                  if re.fullmatch(r"slide[_-]?\d+", str(a.get("platform") or ""), re.I)]
        pptx = getattr(self, "_deck_pptx", None)
        try:
            manifest = export_presentation_pdf(
                self.company_id, assets, title=self._deck_title, filename=filename,
                department_id=self._dept_id, expected_slides=self._requested_slide_count(task),
                pptx=pptx, pptx_filename=named("pptx"),
                source="layout_rendered_slides" if pptx else "local_generated_slide_images",
            )
        except Exception as exc:
            log.warning("PresentationSpecialist local PDF export failed: %s", exc)
            result["pdf_export"] = {"success": False, "error": str(exc)}
            result["output"] = (result.get("output") or "").rstrip() + (
                f"\n\nLocal PDF export is unavailable: {exc}."
            )
            return
        self._keep(manifest)
        # super().run already produced its result before this post-run export.
        # Refresh artifacts so normal delegation harvesting and Documents see it.
        result["artifacts"] = list(self._artifacts)
        file = manifest["files"][0]
        url = f"/api/v1/deliverables/{manifest['report_id']}/{file['name']}"
        result.setdefault("files", []).extend({
            **exported, "report_id": manifest["report_id"], "title": manifest["title"],
            "report_type": "presentation",
            "url": f"/api/v1/deliverables/{manifest['report_id']}/{exported['name']}",
        } for exported in manifest["files"])
        result["pdf_export"] = {"success": True, "slide_count": manifest["slide_count"],
                                "filename": file["name"], "url": url,
                                "source": manifest["source"]}
        result["output"] = (result.get("output") or "").rstrip() + (
            f"\n\n[Open {file['name']}]({url}) — local PDF with "
            f"{manifest['slide_count']} slides."
        )
        editable = next((f for f in manifest["files"] if f.get("format") == "pptx"), None)
        if editable:
            result["pdf_export"]["pptx"] = editable["name"]
            result["output"] += (
                f" [Download {editable['name']}](/api/v1/deliverables/{manifest['report_id']}/"
                f"{editable['name']}) — the same deck as an editable PowerPoint."
            )
        asked = _SLIDE_COUNT_RE.search(task)
        if asked and int(asked.group(1)) > manifest["slide_count"]:
            result["output"] += (
                f" You asked for {asked.group(1)} slides; one deck is planned to at most "
                f"{_MAX_SLIDES}, so this deck has {manifest['slide_count']}."
            )

    def _slide_asset_count(self) -> int:
        return sum(
            1 for a in (getattr(self, "_generated_assets", None) or [])
            if _SLIDE_PLATFORM_RE.search(a.get("platform") or "")
        )

    def _generate_image(self, args: dict) -> tuple[dict, dict]:
        """A picture made during a deck run sits beside the deck, never in a slide's place.

        Slides are set by the layout renderer after the run. An image filed as slide_NN
        would claim that slide's number in the PDF, so it is filed as a deck visual."""
        platform = str(args.get("platform") or "")
        if not platform or _SLIDE_PLATFORM_RE.search(platform):
            args = {**args, "platform": "deck_visual"}
        return super()._generate_image(args)

    @staticmethod
    def _deck_issues(slides: list[dict], required: int | None) -> list[str]:
        from app.services.content.slide_deck import problems

        issues = []
        if required and len(slides) != required:
            issues.append(f"The deck has {len(slides)} slides; it needs exactly {required}.")
        for n, slide in enumerate(slides, start=1):
            issues += [f"Slide {n} ({slide.get('layout') or 'no layout'}): {p}."
                       for p in problems(slide)]
        return issues

    def _plan_deck(self, task: str, output: str) -> tuple[str, list[dict]]:
        """The deck as a title and laid-out slides, each with the layout its content fits."""
        from app.services.content.slide_deck import LAYOUTS, clean, settle

        requested = self._requested_slide_count(task)
        count_brief = (f"Include exactly {requested} slides" if requested
                       else "Include 6-10 slides")
        # Pass the supplied evidence before the neutral profile. Planning bypasses
        # inherited writer branding and critique, which are style guidance rather
        # than proof of product capabilities or competitors' limitations.
        team = getattr(self, "_team_record", "")
        planning_evidence = "\n\n".join(p for p in (
            getattr(self, "_presentation_context", ""),
            ("THE COMPANY'S OWN RECORDS of what its teams did and are doing (read this run; "
             "the only source for any slide about the teams' work):\n" + team) if team else "",
            self._extra_llm_context(f"presentation deck slides {task[:50]}"),
        ) if p)
        today = datetime.now(timezone.utc).strftime("%A %d %B %Y")
        menu = "\n".join(f"- {name}: {what}" for name, what in LAYOUTS.items())
        shape = (
            'Return JSON: {"title": str, "slides": [{"layout": "' + "|".join(LAYOUTS) + '", '
            '"headline": str, "kicker": str, "subtitle": str, "points": [str], '
            '"left": {"heading": str, "points": [str]}, "right": {"heading": str, '
            '"points": [str]}, "stats": [{"value": str, "label": str}], '
            '"steps": [{"label": str, "detail": str}], "quote": str, "attribution": str, '
            '"notes": str}]}. Fill only the fields the chosen layout uses; notes are what '
            "the presenter says aloud and are not printed."
        )
        plan = self._llm_json_ctx(
            _DECK_FACT_RULES + "\n\nPlan a professional slide deck for the task below. Every "
            "word you write is printed on a slide; a renderer sets it in the company's own "
            "colours and typeface, so write the slide copy itself, not art directions. "
            f"Today is {today}; a date on a slide is taken from the records or this, never "
            "worked out.\n"
            f"TASK:\n{task}\n\nEARLIER GENERATED OUTLINE (unverified layout suggestion, "
            f"not factual evidence):\n{output[:2500]}\n\n"
            "Ground every slide in OUR COMPANY from the context above - our real product, "
            "who we serve, what we actually do. Headlines must be specific to us; do NOT "
            "fall back on generic startup lines or stock section names.\n"
            f"LAYOUTS - choose one per slide by the shape of what that slide says:\n{menu}\n"
            "A layout is chosen for its content, never for variety: a slide whose content "
            "lacks the shape a layout needs - numbers the evidence does not give, steps that "
            "are not in order, two sides that are not a pair - uses bullets. With more than "
            "two slides, the first is a title slide and the last a closing slide. A slide is "
            "read at a glance: a headline of a few words, each point one short line, no "
            "paragraphs; what the presenter would explain goes in notes.\n"
            + shape + " " + count_brief + ". Cover all requested positioning, competitor "
            "insights and content themes.",
            evidence=planning_evidence, include_company_context=False, critique_copy=False,
            recall_query=f"presentation deck slides {task[:50]}", max_tokens=4500,
        )
        title = str(plan.get("title") or "").strip()
        slides = [clean(s) for s in plan.get("slides") or [] if s]
        issues = self._deck_issues(slides, requested)
        if slides and issues:
            corrected = self._llm_json_ctx(
                _DECK_FACT_RULES + "\n\nThis slide deck plan cannot be drawn as it stands:\n"
                + "\n".join(f"- {i}" for i in issues) + "\n"
                "Fix exactly these problems from the company's real facts and the existing "
                "outline. Do not repeat slides or invent facts: where a layout's content does "
                "not exist, change the slide's layout instead of making the content up. "
                f"LAYOUTS:\n{menu}\nReturn the full corrected deck, not only the changed "
                "slides. " + shape + "\n"
                f"TASK:\n{task}\n\nEARLIER GENERATED OUTLINE (not factual evidence):\n"
                f"{output[:2500]}\n\nCURRENT PLAN (not factual evidence):\n"
                f"{json.dumps({'title': title, 'slides': slides}, ensure_ascii=False)[:6000]}",
                evidence=planning_evidence, include_company_context=False, critique_copy=False,
                recall_query=f"presentation deck slides {task[:50]}", max_tokens=4500,
            )
            fixed = [clean(s) for s in corrected.get("slides") or [] if s]
            if fixed and len(self._deck_issues(fixed, requested)) < len(issues):
                slides = fixed
                title = str(corrected.get("title") or title).strip()
        slides = self._keep_grounded(slides[:_MAX_SLIDES], task, planning_evidence)
        slides = [s for s in (settle(x) for x in slides) if s]
        # Headlines alone are a table of contents, not a deck: nothing is published
        # rather than a run of title cards reported as finished slides.
        if not any(s.get("points") or s.get("stats") or s.get("steps") or s.get("quote")
                   or s.get("left") or s.get("right") for s in slides):
            return title, []
        return title, slides

    @staticmethod
    def _printed_lines(slides: list[dict]) -> list[tuple[int, str, int | None, str]]:
        """Every line of body copy a slide prints, as (slide, field, index, text)."""
        out: list[tuple[int, str, int | None, str]] = []
        for i, s in enumerate(slides):
            for field in ("subtitle", "quote"):
                if s.get(field):
                    out.append((i, field, None, s[field]))
            out += [(i, "points", j, p) for j, p in enumerate(s.get("points") or [])]
            for side in ("left", "right"):
                out += [(i, side, j, p) for j, p in enumerate((s.get(side) or {}).get("points") or [])]
            out += [(i, "stats", j, f"{x['value']} {x['label']}")
                    for j, x in enumerate(s.get("stats") or [])]
            out += [(i, "steps", j, f"{x['label']}: {x['detail']}".rstrip(": "))
                    for j, x in enumerate(s.get("steps") or [])]
        return out

    def _keep_grounded(self, slides: list[dict], task: str, evidence: str) -> list[dict]:
        """The slides without the lines that state something nothing on record says.

        The planner is told an earlier outline is not a source, and copies it anyway: an
        investor deck once listed "45 prospects researched, 12 qualified" beside records
        that said zero were qualified, with an SEO audit and a carousel series nobody ran.
        A prompt rule had not stopped it, and a pattern check cannot read "45 prospects"
        as a claim. So each printed line gets a named verdict, judged against the same
        evidence the planner had, and code drops the ones from nowhere. A verdict the
        judge leaves out keeps its line: the deck is not emptied by a short answer."""
        lines = self._printed_lines(slides)
        if not lines:
            return slides
        numbered = "\n".join(f"{k}. {text}" for k, (_, _, _, text) in enumerate(lines, start=1))
        ask = (
            "Each numbered line below will be printed on a slide in this company's deck. For "
            "every line, say where what it states comes from, judged only against the TASK "
            "and the evidence you were given - not against what a company or team like this "
            "usually does:\n"
            "- records: the company's own records, stored profile, memory or supplied "
            "evidence state it\n"
            "- task: the task itself states it\n"
            "- proposal: it is a suggestion, plan or ask, and reads as one rather than as "
            "something done\n"
            "- nowhere: it states a fact, count, name, activity or result that none of these "
            "contain\n"
            "A line is only as grounded as its least grounded detail: one count, name or "
            "activity the evidence lacks makes the whole line nowhere. Today is "
            f"{datetime.now(timezone.utc).strftime('%A %d %B %Y')}; a date that is today or "
            "comes from the records is grounded.\n"
            'Return JSON: {"lines": [{"n": int, "from": "records|task|proposal|nowhere"}]} '
            "with one entry per line.\n"
            f"TASK:\n{task}\n\nLINES:\n{numbered}"
        )
        verdict: dict = {}
        # An empty answer is a failed call, not a verdict that every line is fine: ask once
        # more before letting the deck through unchecked.
        for _ in range(2):
            verdict = self._llm_json_ctx(
                ask, evidence=evidence, include_company_context=False, critique_copy=False,
                recall_query=f"presentation deck slides {task[:50]}", max_tokens=2500,
            )
            if verdict.get("lines"):
                break
        else:
            log.warning("PresentationSpecialist grounding check returned nothing; deck unchecked")
        drop = set()
        for row in verdict.get("lines") or []:
            try:
                k = int(row.get("n"))
            except (TypeError, ValueError, AttributeError):
                continue
            if 1 <= k <= len(lines) and str(row.get("from") or "").strip().lower() == "nowhere":
                drop.add(k - 1)
        if not drop:
            return slides
        self._left_out = [lines[k][3] for k in sorted(drop)]
        log.info("PresentationSpecialist left %d unsupported lines off the deck: %s",
                 len(drop), self._left_out[:6])
        gone = {lines[k][:3] for k in drop}
        kept = []
        for i, s in enumerate(slides):
            s = dict(s)
            for field in ("subtitle", "quote"):
                if (i, field, None) in gone:
                    s.pop(field, None)
            for field in ("points", "stats", "steps"):
                s[field] = [x for j, x in enumerate(s.get(field) or []) if (i, field, j) not in gone]
            for side in ("left", "right"):
                if s.get(side):
                    s[side] = {**s[side], "points": [p for j, p in enumerate(s[side].get("points") or [])
                                                     if (i, side, j) not in gone]}
            kept.append(s)
        return kept

    def _build_deck(self, task: str, output: str) -> None:
        """Plan the deck and render it: each slide to a PNG asset shown in the chat, and
        the whole deck to PPTX for _export_local_pdf to publish beside the PDF."""
        low = task.lower()
        if "zoom is now connected" in low or "do not rebuild slide" in low:
            return
        title, slides = self._plan_deck(task, output)
        if not slides:
            log.warning("PresentationSpecialist returned no grounded slide plan")
            return
        self._deck_title = title or self._deck_title

        from app.services.content.asset_generation_service import AssetGenerationService
        from app.services.content.slide_deck import build_deck

        try:
            deck = build_deck(self.company_id, slides, title=self._deck_title)
        except Exception as exc:
            log.warning("PresentationSpecialist could not render the deck: %s", exc)
            return
        svc = AssetGenerationService()
        for num, (png, caption, slide) in enumerate(
                zip(deck["pngs"], deck["captions"], slides), start=1):
            platform = f"slide_{num:02d}"
            asset_id = str(uuid.uuid4())
            path = svc._store_image(self.company_id, asset_id, png)
            svc._save_to_db(
                asset_id=asset_id, company_id=self.company_id, asset_type="image",
                prompt=caption, full_prompt=caption, platform=platform,
                style=f"slide:{slide.get('layout')}", dimensions="1920x1080",
                file_path=str(path), agent_role=self.ROLE, department_id=self._dept_id,
                tags=["slide", "presentation", str(slide.get("layout"))],
            )
            self._generated_assets.append({
                "asset_id": asset_id, "platform": platform, "prompt": caption,
                "source": "slide_layout", "layout": slide.get("layout"),
                "url": f"/api/v1/assets/{asset_id}/file",
            })
        self._deck_pptx = deck["pptx"]

        if not self._external_presentations and self.provider_connected("google_slides"):
            slide_lines = [f"{n}. {caption}" for n, caption in
                           enumerate(deck["captions"], start=1)]
            goal = (f"Create a Google Slides deck titled '{self._deck_title}'. "
                    "Slides:\n" + "\n".join(slide_lines))
            try:
                self._use_external_tool({"provider": "google_slides", "goal": goal})
            except Exception as e:
                log.warning(f"PresentationSpecialist google_slides auto-run failed: {e}")

    def _extra_tools(self) -> list:
        from app.agents.base import tool

        return [tool(
            "team_activity",
            "What this company's teams actually did and are doing, read from its own "
            "records: live missions with each step's state and what was handed back, each "
            "department's recent runs (prospects found, emails sent, weekly reviews, what "
            "stopped them) and what waits on the founder, with dates. Read it whenever the "
            "deck covers the company's own work, progress or results - the teams' work is "
            "known from these records, never from a web search or from what such a team "
            "usually does.",
            {"days": {"type": "integer", "minimum": 1, "maximum": 30,
                      "description": "How far back to look; default 7"}},
            [],
        )]

    def _execute_extra(self, name: str, args: dict) -> tuple[dict, dict] | None:
        if name != "team_activity":
            return None
        from app.services.company.team_activity import team_activity

        record = team_activity(self.company_id, days=args.get("days") or 7)
        # The slide planner runs after this loop; it gets the same record as evidence.
        self._team_record = json.dumps(record, ensure_ascii=False, default=str)[:12000]
        return ({"record": record,
                 "instruction": "Write the slides about the teams from this record, with its "
                                "dates and counts as given. What it does not show did not "
                                "happen as far as the deck is concerned."},
                {"type": "team_activity_fetched", "agent": self.ROLE})

    def _has_capability(self, cap: str) -> bool:
        if cap in ("integrations", "image_generation"):
            return True
        return super()._has_capability(cap)

    def _extra_llm_context(self, recall_query: str) -> str:
        # This is factual deck input, not a writer instruction such as "we ARE
        # this category" that can contaminate a competitor comparison.
        from app.agents.marketing.research_identity import own_company_context, profile_text

        try:
            company = self._agents.get_company(self.company_id) or {}
            identity = own_company_context(company, [str(company.get("name") or "")])
            if identity:
                return ("STORED WORKSPACE PROFILE (our company only; not competitor evidence):\n"
                        + profile_text(identity))
        except Exception as exc:
            log.debug("presentation workspace facts unavailable: %s", exc)
        return ""

    def _specialty_brief(self) -> str:
        return (
            "You are the Presentation Specialist - you build real slide decks, not text outlines.\n"
            + _DECK_FACT_RULES + "\n"
            "DO NOT: write long blog copy (Blake) or run ads (Kai/Logan).\n"
            "HOW A DECK IS MADE HERE: you research and write what the deck says, slide by "
            "slide. After your run each slide is laid out - title, section, points, two "
            "columns, numbers, steps, quote, close - in the company's own colours and "
            "typeface, and delivered as previews in the chat, a PDF and an editable "
            "PowerPoint. You do not draw slides: never call generate_image for a slide, "
            "because an image model misspells the words it paints and nobody can edit "
            "them. Use generate_image only when the founder asks for a picture.\n"
            "Honor the requested slide count exactly. Never call the local PDF a Google "
            "Slides export.\n"
            "UPDATE vs NEW:\n"
            "- User says update/change/edit/fix/rename/title/subtitle → EDIT the last deck "
            "(use_external_tool updates it; system remembers presentation ID).\n"
            "- User says new deck / from scratch / another presentation → CREATE new.\n"
            "- When unsure and a deck exists in this thread, default to UPDATE.\n"
            "WORKFLOW:\n"
            "1. recall/search memory for the company, audience, and any prior deck context; "
            "read team_activity when the deck covers what the company's teams did or are doing.\n"
            "2. Write the deck in your reply: each slide's headline and the points, numbers, "
            "steps or comparison it carries, taken from the records and the supplied evidence.\n"
            "3. If Google Slides is connected, use_external_tool(provider='google_slides', "
            "goal='Create/update deck: slide titles and copy') - it also runs after your turn "
            "with the finished slides if you do not. Only when the task explicitly requires "
            "Google Slides and it is not connected, call use_external_tool to show the "
            "Connect card and report that external dependency.\n"
            "4. After a Google Slides success, give the Open link and presentation ID from "
            "the tool result.\n"
            "5. For follow-up edits, use_external_tool again - edits the existing deck, not a duplicate.\n"
            "RULES: No numbered intake questionnaire. At most ONE question if critical detail is missing. "
            "Never claim a Google Slides deck exists without calling use_external_tool."
        )

    def _delegated_task_suffix(self) -> str:
        return (
            "\n\nDelegated presentation task - write every requested slide's headline and "
            "copy from the company's records; the slides are laid out and exported to PDF "
            "and editable PPTX after your run. Do not generate slide images. "
            "Call use_external_tool(google_slides, ...) when connected or explicitly required."
        )

    def _force_tool_on_delegate(self) -> bool:
        return True

    def record_external_presentation(
        self,
        *,
        link: str,
        resource_id: str | None = None,
        title: str | None = None,
        provider: str = "google_slides",
        edited: bool = False,
    ) -> None:
        name = (title or "Presentation").strip() or "Presentation"
        self._external_presentations.append({
            "link": link,
            "resource_id": resource_id,
            "title": name,
            "provider": provider,
            "edited": edited,
        })

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        if self._external_presentations:
            base["presentations"] = list(self._external_presentations)
            lines = []
            for p in self._external_presentations:
                verb = "Updated" if p.get("edited") else "Created"
                rid = p.get("resource_id") or ""
                link = p.get("link") or ""
                lines.append(f"- {verb} **{p.get('title', 'Presentation')}**")
                if rid:
                    lines.append(f"  - ID: `{rid}`")
                if link:
                    lines.append(f"  - [Open in Google Slides]({link})")
            if lines:
                base["output"] = (base.get("output") or output).rstrip() + (
                    "\n\n**Presentation:**\n" + "\n".join(lines)
                )
        return base
