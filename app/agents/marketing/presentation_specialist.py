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
        self._pictures: dict = {}
        self._logo = None
        self._deck_slides: list[dict] = []

    def run(self, task: str, context: str = "") -> dict:
        self._external_presentations = []
        self._generated_assets = []
        self._deck_pptx = None
        self._presentation_context = context or ""
        self._team_record = ""
        self._left_out = []
        self._pictures, self._logo = {}, None
        self._deck_slides = []
        self._deck_title = "Marketing Plan" if "marketing plan" in task.lower() else "Presentation"
        result = super().run(task, context)
        self._build_deck(task, result.get("output") or "")
        if self._deck_slides:
            # The reply is the deck that was built, not what the loop above said while it
            # was still gathering. That loop has no roster and no records, and has ended
            # "send me the team's names and I can make the deck" on a run whose deck, team
            # gallery included, was finished a moment later - and the founder was shown both.
            result["output"] = self._deck_reply()
            # ...and the build is recorded as work. It is a step after the loop, not a tool
            # in it, so the run looked as if it had only read memory: the honesty check
            # downstream saw "recall" alone and told the founder nothing had been made.
            result["tools_used"] = list(result.get("tools_used") or []) + [
                f"build_slide_deck - laid out {len(self._deck_slides)} slides and published "
                "them as slide images, a PDF and an editable PowerPoint file"]
            result["changed_something"] = True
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

    def _deck_reply(self) -> str:
        """What was built, slide by slide - the words the founder is told the deck holds."""
        slides = self._deck_slides
        placed = sum(1 for s in slides if s.get("layout") == "picture") + sum(
            len(s.get("items") or []) for s in slides if s.get("layout") == "gallery")
        made = [f"Built **{self._deck_title}**: {len(slides)} slides, set in the company's own "
                "colours and typeface"
                + (", with its logo" if self._logo is not None else "")
                + (f" and {placed} picture{'s' if placed != 1 else ''} from its own website"
                   if placed else "") + "."]
        made += [f"{n}. {s.get('headline') or s.get('quote') or ''}".rstrip()
                 for n, s in enumerate(slides, start=1)]
        return "\n".join(made)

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

    def _site_pictures(self) -> str:
        """Read the company's own pictures off its site, once per deck, and return the
        list the planner chooses from ("" when the site has none it can place)."""
        from app.services.content.deck_pictures import site_pictures

        self._pictures, self._logo = {}, None
        try:
            got = site_pictures(self._company_website())
        except Exception as exc:
            log.warning("PresentationSpecialist could not read site pictures: %s", exc)
            return ""
        self._logo = got["logo"].image if got.get("logo") else None
        # An uploaded logo wins: the founder put it there because the site's was wrong.
        try:
            from app.services.company.brand_logo_service import founder_logo_image
            self._logo = founder_logo_image(self.company_id) or self._logo
        except Exception as exc:
            log.debug("founder logo unavailable for the deck: %s", exc)
        self._pictures = {pic.id: pic.image for pic in got.get("pictures") or []}
        return "\n".join(pic.listing() for pic in got.get("pictures") or [])

    def _team_roster(self) -> str:
        """Who works in this company's departments, from its own org chart.

        A slide that names people needs their roles from somewhere. Without the roster the
        planner captioned the Sales team from what the names suggested - the director as a
        prospector, the prospector as the one who sends email - and the grounding check,
        having no roster either, could only strike every caption."""
        try:
            rows = [r for r in self._agents.get_all_by_company(self.company_id) or []
                    if not r.get("is_temporary")]
        except Exception as exc:
            log.debug("presentation team roster unavailable: %s", exc)
            return ""
        teams: dict[str, list[str]] = {}
        names: dict[str, str] = {}
        for row in rows:
            dept_id = str(row.get("department_id") or "")
            if dept_id not in names:
                try:
                    names[dept_id] = str((self._agents.get_department(dept_id) or {}).get("name")
                                         or "Team")
                except Exception:
                    names[dept_id] = "Team"
            role = str(row.get("role") or "").replace("_", " ").strip()
            covers = str(row.get("field") or "").strip()
            teams.setdefault(names[dept_id], []).append(
                " - ".join(x for x in (str(row.get("name") or "").strip(), role, covers) if x))
        if not teams:
            return ""
        return ("THE COMPANY'S TEAM, from its own org chart (name - role - what they cover):\n"
                + "\n".join(f"{team}: " + "; ".join(people) for team, people in teams.items()))

    def _promised(self, plan: dict) -> dict[str, str]:
        """The pictures the planner itself said belong in this deck: id -> what it shows.

        Asked for as its own field, before the slides, because left as a judgement inside
        the slide list it was skipped: with sixteen pictures of the people the deck was
        about on offer, the planner placed none, then one. Naming each picture's use first
        makes it a decision, and one code can hold the slides to."""
        pictures = getattr(self, "_pictures", None) or {}
        out = {}
        for row in plan.get("pictures") or []:
            if not isinstance(row, dict):
                continue
            pid = str(row.get("id") or "").strip().lower()
            if pid in pictures and str(row.get("use") or "").strip().lower() in ("picture", "gallery"):
                out[pid] = str(row.get("shows") or "").strip()
        return out

    def _deck_language(self, task: str, profile: str) -> tuple[str, bool]:
        """(the language to write the deck in, whether the task named it).

        Its own question, asked before the plan, and its answer is handed to the planner as
        a name. Left inside the plan it was answered by habit: a product-review deck
        requested in Hinglish came back in Devanagari, the planner having filed "typed in
        Hindi" under "asks for Hindi" - and told only to use "the language the company's
        material is in", it still wrote Hindi first on four runs of four and had to be sent
        back each time. "Write every slide in English" leaves nothing to work out."""
        try:
            said = self.llm_json(
                "A founder asked for a slide deck with the message below. Answer two things.\n"
                "1. Does the message say, in words, which language the DECK must be written "
                "in? A message merely typed in some language says nothing about the deck's: "
                "people ask in the language they chat in for work written in the language "
                "they do business in. Only a message that names the language it wants the "
                "deck in counts.\n"
                "2. Which language is the COMPANY PROFILE excerpt written in?\n"
                'Return JSON: {"names_a_language_for_the_deck": true|false, "language": '
                '"<that language, in English, or empty>", "profile_language": "<in English, '
                'or empty when there is no excerpt>"}\n'
                f"MESSAGE:\n{task[:1500]}\n\nCOMPANY PROFILE excerpt:\n{profile[:700]}",
                "", max_tokens=150)
        except Exception as exc:
            log.debug("presentation language question skipped: %s", exc)
            return "", False
        if not isinstance(said, dict):
            return "", False
        asked = (str(said.get("language") or "").strip()
                 if said.get("names_a_language_for_the_deck") is True else "")
        return asked or str(said.get("profile_language") or "").strip(), bool(asked)

    @staticmethod
    def _language_issue(plan: dict, want: str = "", asked: bool = False) -> str:
        """A deck written in a language nobody chose: not the one the task named, and when
        it named none, not the one the company's own material is in."""
        lang = plan.get("language")
        if not isinstance(lang, dict):
            return ""
        own, deck = (str(lang.get(k) or "").strip().lower() for k in ("company_material", "deck"))
        want = (want or "").strip().lower() or own
        if not (deck and want) or want in deck or deck in want:
            return ""
        return (f"The slides are written in {deck}, but "
                + (f"the task asks for {want}" if asked else
                   f"the company's own material is in {want} and the task names no other "
                   "language")
                + f": rewrite every slide in {want}.")

    def _deck_issues(self, slides: list[dict], required: int | None,
                     promised: dict[str, str] | None = None,
                     plan: dict | None = None,
                     language: tuple[str, bool] = ("", False)) -> list[str]:
        from app.services.content.slide_deck import problems

        wrong_language = self._language_issue(plan or {}, *language)
        issues = [wrong_language] if wrong_language else []
        wrong_count = bool(required and len(slides) != required)
        if wrong_count:
            issues.append(f"The deck has {len(slides)} slides; it needs exactly {required}.")
        # How wrong the plan is, for choosing between it and a corrected one. A count of
        # problems put a deck in the wrong language - wrong on every slide - on a level with
        # one slide short a point, and a corrected plan that fixed the language while
        # tripping one small thing was thrown away for the Devanagari one it replaced.
        self._plan_badness = 100 * bool(wrong_language) + 10 * wrong_count - len(issues)
        for n, slide in enumerate(slides, start=1):
            issues += [f"Slide {n} ({slide.get('layout') or 'no layout'}): {p}."
                       for p in problems(slide, getattr(self, "_pictures", None) or {})]
        placed = {s.get("picture") for s in slides if s.get("layout") == "picture"} | {
            x.get("picture") for s in slides if s.get("layout") == "gallery"
            for x in s.get("items") or []}
        issues += [f"You said picture {pid} ({shows or 'no description'}) belongs in this deck, "
                   "but no slide places it: give it a picture or gallery slide, or set its "
                   "use to none."
                   for pid, shows in (promised or {}).items() if pid not in placed]
        self._plan_badness += len(issues)
        return issues

    def _plan_deck(self, task: str, output: str) -> tuple[str, list[dict]]:
        """The deck as a title and laid-out slides, each with the layout its content fits."""
        from app.services.content.slide_deck import LAYOUTS, PICTURE_LAYOUTS, clean, settle

        listing = self._site_pictures()
        layouts = {name: what for name, what in LAYOUTS.items()
                   if listing or name not in PICTURE_LAYOUTS}
        requested = self._requested_slide_count(task)
        count_brief = (f"Include exactly {requested} slides" if requested
                       else "Include 6-10 slides")
        # Pass the supplied evidence before the neutral profile. Planning bypasses
        # inherited writer branding and critique, which are style guidance rather
        # than proof of product capabilities or competitors' limitations.
        # Read here when the loop did not: whether to look at the records was left to the
        # loop, and asked "what happened this week" it recalled memory three times, never
        # opened them, and the deck said "weekly analytics report generated and shared".
        if not getattr(self, "_team_record", ""):
            try:
                self._read_team_record()
            except Exception as exc:
                log.warning("PresentationSpecialist could not read the team records: %s", exc)
        team = getattr(self, "_team_record", "")
        planning_evidence = "\n\n".join(p for p in (
            getattr(self, "_presentation_context", ""),
            ("THE COMPANY'S OWN RECORDS of what its teams did and are doing (read this run; "
             "the only source for any slide about the teams' work):\n" + team) if team else "",
            self._team_roster(),
            self._extra_llm_context(f"presentation deck slides {task[:50]}"),
        ) if p)
        today = datetime.now(timezone.utc).strftime("%A %d %B %Y")
        language = self._deck_language(
            task, self._extra_llm_context(f"presentation deck slides {task[:50]}"))
        write_in = (
            f"Write every slide in {language[0]}: the task asks for it."
            if language[1] else
            (f"Write every slide in {language[0]}: it is the language the company's own "
             "profile is written in, and the task names no other. " if language[0] else
             "Write every slide in the language the company's own profile and records above "
             "are written in. ")
            + "The language this task happens to be typed in, or an earlier outline was "
              "drafted in, is not a request for a deck in it: a phrase taken from either "
              "for a headline or a point is translated, never copied across.")
        menu = "\n".join(f"- {name}: {what}" for name, what in layouts.items())
        # The pictures are named by their own alt text or file name and nothing else is
        # known about them, so the planner is told exactly that: what a picture shows is
        # read from its name and the company's records. It is also told to USE them. The
        # first wording only warned ("no picture fits most slides"), and given sixteen
        # pictures of the very people the deck was about, the planner placed none.
        gallery = (
            "\nPICTURES - the company's own, read off its website just now, each listed as "
            "id: \"the name its site gives it\" (shape, size, where it was found). These are "
            "the only pictures this deck can have. A deck that shows the people and the "
            "product it talks about is read; one that only names them is skimmed. So "
            "wherever a slide is about someone or something a listed picture shows - a "
            "person, a team, the product - that slide takes the picture layout for one "
            "picture or the gallery layout for several, referring to each by its id. What a "
            "picture shows is known only from its name together with the company's records: "
            "place it where those tell you, leave it out where they do not, and never "
            f"describe a picture that is not listed.\n{listing}\n"
        ) if listing else ""
        shape = (
            'Return JSON: {"language": {"company_material": "<the language the company\'s '
            'profile and records above are written in>", "deck": "<the language every slide '
            'below is written in>"}, "title": str, '
            + ('"pictures": [{"id": "<a listed picture id>", "shows": "<who or what it is, as '
               'far as its name and the records say>", "use": "picture|gallery|none"}], '
               if listing else "")
            + '"slides": [{"layout": "' + "|".join(layouts) + '", '
            '"headline": str, "kicker": str, "subtitle": str, "points": [str], '
            '"left": {"heading": str, "points": [str]}, "right": {"heading": str, '
            '"points": [str]}, "stats": [{"value": str, "label": str}], '
            '"steps": [{"label": str, "detail": str}], "bars": [{"label": str, "value": str}], '
            + ('"picture": "<a listed picture id>", "items": [{"picture": "<a listed picture '
               'id>", "name": str, "detail": str}], ' if listing else "")
            + '"quote": str, "attribution": str, "notes": str}]}. Fill only the fields the '
            "chosen layout uses; notes are what the presenter says aloud and are not printed."
            + (" Decide the pictures first, one entry for every listed picture: `picture` "
               "when it alone shows what one slide is about, `gallery` when it belongs "
               "beside others of its kind (up to 8 on a slide), `none` when this deck is not "
               "about what it shows or its name does not tell you. Every picture you mark "
               "picture or gallery is then placed on a slide." if listing else "")
        )
        def planned(instruction: str) -> dict:
            # A reply with no slides is one that was cut off or came back malformed - a
            # ten-slide plan with speaker notes and a line per picture once ran past the
            # token limit mid-object - not a decision that the deck has none. Ask once more.
            reply: dict = {}
            for _ in range(2):
                reply = self._llm_json_ctx(
                    instruction, evidence=planning_evidence, include_company_context=False,
                    critique_copy=False, recall_query=f"presentation deck slides {task[:50]}",
                    max_tokens=8000,
                )
                if reply.get("slides"):
                    break
            return reply

        plan = planned(
            _DECK_FACT_RULES + "\n\nPlan a professional slide deck for the task below. Every "
            "word you write is printed on a slide; a renderer sets it in the company's own "
            "colours and typeface, so write the slide copy itself, not art directions. "
            f"Today is {today}; a date on a slide is taken from the records or this, never "
            "worked out. " + write_in + "\n"
            f"TASK:\n{task}\n\nEARLIER GENERATED OUTLINE (unverified layout suggestion, "
            f"not factual evidence):\n{output[:2500]}\n\n"
            "Ground every slide in OUR COMPANY from the context above - our real product, "
            "who we serve, what we actually do. Headlines must be specific to us; do NOT "
            "fall back on generic startup lines or stock section names.\n"
            f"LAYOUTS - choose one per slide by the shape of what that slide says:\n{menu}\n"
            + gallery +
            "A layout is chosen for its content, never for variety: a slide whose content "
            "lacks the shape a layout needs - numbers the evidence does not give, steps that "
            "are not in order, two sides that are not a pair - uses bullets. With more than "
            "two slides, the first is a title slide and the last a closing slide. A slide is "
            "read at a glance: a headline of a few words, each point one short line, no "
            "paragraphs; what the presenter would explain goes in notes.\n"
            + shape + " " + count_brief + ". Cover all requested positioning, competitor "
            "insights and content themes."
        )
        title = str(plan.get("title") or "").strip()
        slides = [clean(s) for s in plan.get("slides") or [] if s]
        issues = self._deck_issues(slides, requested, self._promised(plan), plan, language)
        badness = self._plan_badness
        if slides and issues:
            corrected = planned(
                _DECK_FACT_RULES + "\n\nThis slide deck plan cannot be drawn as it stands:\n"
                + "\n".join(f"- {i}" for i in issues) + "\n"
                "Fix exactly these problems from the company's real facts and the existing "
                "outline. Do not repeat slides or invent facts: where a layout's content does "
                "not exist, change the slide's layout instead of making the content up. "
                f"LAYOUTS:\n{menu}\n" + gallery + "Return the full corrected deck, not only "
                "the changed slides. " + shape + "\n"
                f"TASK:\n{task}\n\nEARLIER GENERATED OUTLINE (not factual evidence):\n"
                f"{output[:2500]}\n\nCURRENT PLAN (not factual evidence):\n"
                f"{json.dumps({'title': title, 'slides': slides}, ensure_ascii=False)[:6000]}"
            )
            fixed = [clean(s) for s in corrected.get("slides") or [] if s]
            self._deck_issues(fixed, requested, self._promised(corrected), corrected, language)
            if fixed and self._plan_badness < badness:
                slides = fixed
                title = str(corrected.get("title") or title).strip()
        slides = self._in_language(slides[:_MAX_SLIDES], language[0])
        slides = self._keep_grounded(slides, task, planning_evidence)
        slides = [s for s in (settle(x, self._pictures) for x in slides) if s]
        # Headlines alone are a table of contents, not a deck: nothing is published
        # rather than a run of title cards reported as finished slides.
        if not any(s.get("points") or s.get("stats") or s.get("steps") or s.get("quote")
                   or s.get("left") or s.get("right") or s.get("items") or s.get("bars")
                   for s in slides):
            return title, []
        return title, slides

    @staticmethod
    def _text_slots(slides: list[dict]) -> list[tuple]:
        """Every piece of wording a slide prints, as (container, key) so it can be rewritten
        in place. Values and people's names are not wording and are left out."""
        slots: list[tuple] = []
        for s in slides:
            slots += [(s, k) for k in ("headline", "kicker", "subtitle", "quote", "attribution")
                      if s.get(k)]
            slots += [(s["points"], j) for j in range(len(s.get("points") or []))]
            for side in ("left", "right"):
                column = s.get(side)
                if column:
                    slots += [(column, "heading")] if column.get("heading") else []
                    slots += [(column["points"], j) for j in range(len(column.get("points") or []))]
            slots += [(x, "label") for x in s.get("stats") or [] if x.get("label")]
            slots += [(x, k) for x in s.get("steps") or [] for k in ("label", "detail") if x.get(k)]
            slots += [(x, "detail") for x in s.get("items") or [] if x.get("detail")]
            slots += [(x, "label") for x in s.get("bars") or [] if x.get("label")]
        return slots

    def _in_language(self, slides: list[dict], language: str) -> list[dict]:
        """The slides with every line that drifted out of the deck's language put back in it.

        The planner is told the language by name and still lifts a phrase from the request:
        an English deck asked for in Hinglish kept "Zavorik kya hai?" and "Is hafte ka kaam"
        as two of its six headlines. Telling it again does not stop that, so the lines are
        read once more by something asked only this, and code makes the changes - nothing
        is returned for a line already in the language, so a clean deck costs one short
        answer."""
        slots = self._text_slots(slides)
        if not (language and slots):
            return slides
        numbered = "\n".join(f"{k}. {box[key]}" for k, (box, key) in enumerate(slots, start=1))
        try:
            said = self.llm_json(
                f"These numbered lines are the text of a slide deck that must be written in "
                f"{language}. Return ONLY the lines that are not already written in "
                f"{language}, each rewritten in {language} with the same meaning and about "
                "the same length. Names of people, companies and products stay exactly as "
                f"they are, and so does every number. A line already in {language} is left "
                "out of your answer.\n"
                'Return JSON: {"rewrites": [{"n": int, "text": str}]}\n'
                f"LINES:\n{numbered}", "", max_tokens=2500)
        except Exception as exc:
            log.debug("presentation language pass skipped: %s", exc)
            return slides
        changed = 0
        for row in (said.get("rewrites") if isinstance(said, dict) else None) or []:
            try:
                k, text = int(row.get("n")), str(row.get("text") or "").strip()
            except (TypeError, ValueError, AttributeError):
                continue
            if 1 <= k <= len(slots) and text and text != slots[k - 1][0][slots[k - 1][1]]:
                slots[k - 1][0][slots[k - 1][1]] = text
                changed += 1
        if changed:
            log.info("PresentationSpecialist put %d line(s) back into %s", changed, language)
        return slides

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
            out += [(i, "items", j, f"{x['name']}: {x['detail']}".rstrip(": "))
                    for j, x in enumerate(s.get("items") or [])]
            out += [(i, "bars", j, f"{x['label']}: {x['value']}")
                    for j, x in enumerate(s.get("bars") or [])]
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
        # A line is read on its slide. Judged alone, "Coordinates Marketing and Sales" has
        # no subject and was struck; under its headline, "Alex - AI Chief of Staff", it is
        # what the company's own profile says.
        rows, on = [], None
        for k, (i, _, _, text) in enumerate(lines, start=1):
            if i != on:
                rows.append(f'ON THE SLIDE "{slides[i].get("headline") or "untitled"}":')
                on = i
            rows.append(f"{k}. {text}")
        numbered = "\n".join(rows)
        ask = (
            "Each numbered line below will be printed on a slide in this company's deck, "
            "listed under the headline of the slide it sits on and read as being about that "
            "headline's subject. For every line, say where what it states comes from, judged "
            "only against the TASK and the evidence you were given - not against what a "
            "company or team like this usually does:\n"
            "- records: the company's own records, stored profile, memory or supplied "
            "evidence state it\n"
            "- task: the task itself states it\n"
            "- proposal: it is a suggestion, plan or ask, and reads as one rather than as "
            "something done\n"
            "- label: it only names or frames what the deck or slide is - a title, a heading, "
            "a period of time - and asserts nothing that could be true or false\n"
            "- nowhere: it states a fact, count, name, activity or result that none of these "
            "contain\n"
            "Judge the facts, not the wording: a line that says in other words what the "
            "evidence says is grounded, however it is phrased or shortened. A line is only as "
            "grounded as its least grounded fact, though: one count, name, activity or result "
            "the evidence does not contain makes the whole line nowhere. Today is "
            f"{datetime.now(timezone.utc).strftime('%A %d %B %Y')}; a date that is today or "
            "comes from the records is grounded.\n"
            'Return JSON: {"lines": [{"n": int, "from": "records|task|proposal|label|nowhere"}]} '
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
            for field in ("points", "stats", "steps", "items", "bars"):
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
            deck = build_deck(self.company_id, slides, title=self._deck_title,
                              pictures=self._pictures, logo=self._logo)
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
        self._deck_slides = slides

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

    def _read_team_record(self, days: int = 7) -> dict:
        from app.services.company.team_activity import team_activity

        record = team_activity(self.company_id, days=days)
        self._team_record = json.dumps(record, ensure_ascii=False, default=str)[:12000]
        return record

    def _execute_extra(self, name: str, args: dict) -> tuple[dict, dict] | None:
        if name != "team_activity":
            return None
        # The slide planner runs after this loop; it gets the same record as evidence.
        record = self._read_team_record(args.get("days") or 7)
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
            "columns, numbers, a bar chart, steps, quote, close - in the company's own "
            "colours and typeface, with its own logo and the pictures published on its own "
            "website where one shows what a slide is about, and delivered as previews in "
            "the chat, a PDF and an editable PowerPoint. You do not draw slides: never call generate_image for a slide, "
            "because an image model misspells the words it paints and nobody can edit "
            "them. Use generate_image only when the founder asks for a picture.\n"
            "The deck is built from what you write on every run and needs no connected app: "
            "never tell the founder it will be built, branded or sent once Google Slides is "
            "connected - Google Slides is one more copy of a deck that already exists.\n"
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
