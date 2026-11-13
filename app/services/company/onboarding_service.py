import json
import threading
from app.repositories.search_config_repository import SearchConfigRepository
from app.repositories.company_repository import CompanyRepository, CompanyMemberRepository
from app.repositories.department_repository import DepartmentRepository, DepartmentEmployeeRepository
from app.repositories.department_template_repository import DepartmentTemplateRepository
from app.repositories.user_repository import UserSessionRepository
from app.repositories.role_repository import RoleRepository
from app.core.exceptions import NotFoundException, BadRequestException
from app.core.logger import get_logger

log = get_logger(__name__)

# The only departments Agentra ships as ready-made teams - each has a curated roster,
# a wired hierarchy and real workflows behind it. Anything else a company needs
# (Product, Engineering, Legal, Ops…) it creates itself: those teams are built on
# demand, scoped to that company_id, and are NOT platform defaults. Keeping the
# catalog to what we genuinely support stops new signups from seeing a wall of
# half-empty teams that look like someone else's org.
CORE_DEPARTMENTS = ("Marketing", "Sales", "Finance", "HR & People")

# Loose aliases founders type in chat ("hr", "people team") → canonical catalog name.
_CORE_DEPT_ALIASES = {
    "marketing": "Marketing",
    "sales": "Sales",
    "finance": "Finance",
    "hr": "HR & People",
    "hr & people": "HR & People",
    "people": "HR & People",
    "human resources": "HR & People",
    "talent": "HR & People",
}


def resolve_core_department(name: str | None, task: str = "") -> str | None:
    """The catalog team that OWNS this work, or None if no catalog team does.

    The alias table below is a fast path, not the answer. It holds four words, so a
    founder asking for a blog post got a department called "Content", which is in no
    table, and was offered a one-off ephemeral agent instead of the Marketing team that
    already contains a content writer, an SEO specialist and a brand voice specialist.
    Content, SEO, social, brand, ads, growth, PR, demand gen - every one of them is
    Marketing, and every one of them missed. Extending the table only moves the edge.

    So a miss asks a model which catalog team owns the work, with the task in hand. The
    table stays because when it hits it is right and free.
    """
    hit = match_core_department(name)
    if hit:
        return hit
    raw = (name or "").strip()
    if not raw and not (task or "").strip():
        return None
    try:
        from app.agents.base import GROQ_TEMPERATURE_CHAT, llm
        import json as _json
        import re as _re
        resp = llm(
            [{"role": "system", "content": (
                "A founder asked for work. Say which of these standing teams would own it "
                f"in a normal company: {', '.join(CORE_DEPARTMENTS)}.\n"
                "Answer with the team that would actually do the work, not the one whose "
                "name is closest to the words used. Return null when no team on that list "
                "would own it - specialist or technical work usually would not.\n"
                'Return ONLY JSON: {"department": "<one of the names, or null>"}'
            )},
             {"role": "user", "content": (
                 f"They described the team as: {raw or 'not stated'}\n"
                 f"The work they asked for: {(task or 'not stated')[:400]}"
             )}],
            None, GROQ_TEMPERATURE_CHAT, max_tokens=80,
        )
        out = (resp.choices[0].message.content or "").strip()
        m = _re.search(r"\{.*\}", out, _re.S)
        picked = str((_json.loads(m.group(0)) if m else {}).get("department") or "").strip()
    except Exception as e:
        log.warning(f"department resolve failed for '{raw}': {e}")
        return None
    return match_core_department(picked)


def match_core_department(name: str | None) -> str | None:
    """Canonical CORE_DEPARTMENTS name if `name` refers to a catalog team, else None."""
    raw = (name or "").strip().lower()
    if not raw:
        return None
    for suffix in (" team", " department", " dept"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)].strip()
            break
    if raw in _CORE_DEPT_ALIASES:
        return _CORE_DEPT_ALIASES[raw]
    for core in CORE_DEPARTMENTS:
        if core.lower() == raw:
            return core
    return None


class OnboardingService:

    # Signup and completion can overlap while the site is still being read. Keep one
    # research pass and one welcome delivery in flight per company in this process.
    _work_lock = threading.Lock()
    _profile_locks: dict[str, threading.RLock] = {}
    _welcome_locks: dict[str, threading.Lock] = {}
    _research_running: set[str] = set()
    _welcome_timers: dict[str, threading.Timer] = {}
    _WELCOME_RETRY_SECONDS = (30, 120)

    @classmethod
    def _profile_lock(cls, company_id: str):
        with cls._work_lock:
            return cls._profile_locks.setdefault(company_id, threading.RLock())

    @classmethod
    def _welcome_lock(cls, company_id: str):
        with cls._work_lock:
            return cls._welcome_locks.setdefault(company_id, threading.Lock())

    def __init__(self):
        self._company_repo = CompanyRepository()
        self._member_repo = CompanyMemberRepository()
        self._dept_repo = DepartmentRepository()
        self._dept_employee_repo = DepartmentEmployeeRepository()
        self._template_repo = DepartmentTemplateRepository()
        self._session_repo = UserSessionRepository()
        self._role_repo = RoleRepository()
        self._search_cfg = SearchConfigRepository()

    def create_company(self, user_id: str, data: dict) -> dict:
        company = self._company_repo.create({
            "owner_id": user_id,
            "name": data["name"],
            "website": data.get("website"),
            "industry": data.get("industry"),
            "description": data.get("description"),
            "company_size": data.get("company_size"),
            "knowledge": data.get("knowledge"),
            # From the browser at sign-up. Null when the client did not send one, and the
            # clock then falls back to UTC - which is a working default and the wrong time
            # of day for everyone outside it.
            "timezone": data.get("timezone"),
            "onboarding_completed": False,
        })
        # LinkedIn, X and the signup answers: their own write, so a database one migration
        # behind still creates the company.
        from app.services.company.company_service import save_presence
        company = save_presence(self._company_repo, company["id"], data) or company

        search_fields = {}
        for k in ("target_audience", "target_markets", "competitors", "goals"):
            if data.get(k):
                search_fields[k] = data[k]
        if search_fields:
            self._search_cfg.upsert(company["id"], search_fields)

        owner_role = self._role_repo.get_by_name("owner")
        if not owner_role:
            raise NotFoundException("Owner role not found. Run migrations first.")

        self._member_repo.create({
            "company_id": company["id"],
            "user_id": user_id,
            "role_id": owner_role["id"],
        })

        self._session_repo.set_active_workspace(user_id, company["id"])
        from app.core.dependencies import _bust_session_cache
        _bust_session_cache(user_id)

        self._kickoff_profile_research(
            company["id"],
            website=company.get("website") or "",
            competitors=data.get("competitors") or [],
        )

        log.info(f"Company created: {company['id']} by user {user_id}")
        return company

    # Bound the signup-time research: a founder can list many rivals, and each one
    # costs a search + a crawl. The rest can be researched on demand later.
    _MAX_AUTO_COMPETITORS = 3

    @staticmethod
    def _ask_about_unreadable_site(company_id: str, website: str, out: dict) -> None:
        """Tell the founder we could not read their site, by recording the question.

        The competitor gap already worked this way and the site gap did not: a founder
        whose site refuses crawlers, or is a shell an old parser could not read, got a
        silently empty knowledge sheet and a log line nobody sees. Everything downstream
        then behaved as though the company had said nothing about itself - the comment
        classifier holding back questions their own pricing page answers, writers with no
        product facts - and the founder had no way to know why.

        Recording IS the asking: Alex reads open questions into his context every turn.
        """
        from app.repositories.open_question_repository import OpenQuestionRepository

        # The crawler already writes the sentence for each of these cases and knows which
        # one happened; repeating that judgement here is how the two drift apart.
        detail = (str(out.get("note") or "").strip()
                  or str(out.get("error") or "").strip()
                  or "we could not read it").rstrip(". ")
        try:
            OpenQuestionRepository().ask(
                company_id,
                f"I could not read {website} - {detail}. Can you paste your product "
                "description, what it costs, and who it is for? Without it your team is "
                "writing from the few lines on the signup form.",
                subject_kind="company_site",
                subject_id=company_id,
                subject_label="website",
            )
            log.info(f"site[{company_id[:8]}]: asked the founder for what we could not read")
        except Exception as e:
            log.warning(f"could not record the unreadable-site question: {e}")

    @staticmethod
    def _research_gaps(company_id: str, *, website: str, competitors: list) -> dict:
        """What onboarding research this company is still missing.

        Reads rather than assumes, so the whole step can be run again safely. Failing to
        read is treated as "missing": doing the work twice costs a crawl, skipping it
        wrongly costs the founder a workspace that never learns who they are.
        """
        from app.db.client import supabase

        knowledge_missing = True
        try:
            row = (supabase.table("companies").select("knowledge")
                   .eq("id", company_id).maybe_single().execute())
            # The SITE'S section, not the column: the founder can answer gaps and upload
            # documents into the same sheet before this runs, and a sheet holding only
            # their pricing sheet has still never been given what the site says.
            from app.services.memory.company_knowledge_service import has_site_section
            knowledge_missing = not has_site_section(
                str(((row.data if row else None) or {}).get("knowledge") or ""))
        except Exception as e:
            log.debug(f"knowledge gap check failed for {company_id}: {e}")

        # The kind lives in `memory_type`, and `title` is null on these rows - the name
        # travels in the content, written by _analyze_competitor as "Competitor: <name>:".
        # Checked against the real rows rather than the column names the save call
        # appears to use, because the first version of this check read `title` and
        # reported every competitor as still pending.
        researched = ""
        try:
            rows = (supabase.table("memories").select("content")
                    .eq("company_id", company_id)
                    .eq("memory_type", "competitor_intel").execute()).data or []
            researched = " ".join(str(r.get("content") or "") for r in rows).lower()
        except Exception as e:
            log.debug(f"competitor gap check failed for {company_id}: {e}")

        pending = [n for n in (competitors or [])
                   if f"competitor: {n.strip().lower()}" not in researched]
        log.info(f"research gaps for {company_id[:8]}: knowledge={knowledge_missing} "
                 f"competitors_pending={len(pending)}")
        return {"knowledge": knowledge_missing, "competitors": pending}

    @classmethod
    def _kickoff_profile_research(
        cls, company_id: str, *, website: str, competitors: list,
    ) -> None:
        """Right after signup, go and LEARN the company: crawl the founder's own site,
        research named competitors, then set brand strategy once from that evidence.

        Without this the teams only ever know the few lines typed into the form - they
        have the string 'Mindra' and nothing behind it, so any comparison or positioning
        work gets invented. Here the real facts land in company memory before the
        founder's first message.

        Runs in ONE background thread (onboarding must never wait on slow sites). Crawl
        findings go to MEMORY + `companies.knowledge`. Brand strategy writes the shared
        `brand_profile` every writer (incl. demand gen) recalls. Profile form fields are
        still not auto-filled from the homepage - that path invents audiences.
        """
        names = [str(c).strip() for c in (competitors or []) if str(c).strip()]
        names = names[:cls._MAX_AUTO_COMPETITORS]
        if not website and not names:
            return

        def research() -> None:
            try:
                from app.agents.ceo.agent import CeoAgent
                agent = CeoAgent(company_id)
            except Exception as e:
                log.warning(f"Profile research could not start for {company_id}: {e}")
                return

            # ONLY WHAT IS ACTUALLY MISSING. This used to be a one-shot: a daemon thread
            # fired at signup, and if it died - a deploy landing mid-onboarding, a
            # restart, a crash - the company was left permanently without its knowledge
            # sheet, its competitor research and its positioning, with nothing to notice
            # and nothing to retry. Asking what is missing before doing the work makes the
            # whole step safe to run again, which is what lets `complete_onboarding` run
            # it a second time as a net.
            gaps = cls._research_gaps(company_id, website=website, competitors=names)

            if website and gaps["knowledge"]:
                try:
                    result, _ = agent._analyze_website({"url": website, "memory_only": True})
                    if result.get("success"):
                        log.info(f"Website analysed into memory for {company_id}")
                    else:
                        log.info(f"Website analysis skipped for {company_id}: {result.get('error')}")
                except Exception as e:
                    log.warning(f"Website auto-analysis failed for {company_id}: {e}")

                # And a fact sheet in `knowledge`, which the docstring above rules out for
                # the OTHER profile fields - correctly, because "target markets" would be
                # us asserting something the founder never said. This one is different in
                # kind: it is labelled "From <site> (auto-extracted)" and it only ever
                # contains statements the site itself makes.
                #
                # It matters because of what reads it. Alex's prompt does, and so does the
                # comment classifier - which holds back every question needing a fact.
                # With this empty, "what does it cost" goes to the founder even though the
                # answer is on their own pricing page.
                try:
                    from app.services.memory.company_knowledge_service import refresh
                    out = refresh(company_id, url=website)
                    log.info(f"Knowledge sheet for {company_id}: "
                             f"{'ok' if out.get('ok') else out.get('error')}")
                    if not out.get("ok"):
                        cls._ask_about_unreadable_site(company_id, website, out)
                except Exception as e:
                    log.warning(f"Knowledge sheet failed for {company_id}: {e}")

            for name in gaps["competitors"]:
                try:
                    result, _ = agent._analyze_competitor({"name": name})
                    if result.get("success"):
                        log.info(f"Competitor researched for {company_id}: {name}")
                    else:
                        log.info(f"Competitor '{name}' not researched: {result.get('error')}")
                except Exception as e:
                    log.warning(f"Competitor auto-research failed for '{name}': {e}")

            # THE COMPANY'S OWN LOOK, from the same site the crawl just read. It sits
            # here, with strategy and voice, because it is the same kind of thing: read
            # once from evidence, then relied on by everyone. Left out, every image made
            # in the founder's first weeks is built by a system that knows how they sound
            # and not what they look like.
            if website:
                try:
                    cls._ensure_brand_visuals(company_id, website=website)
                except Exception as e:
                    log.warning(f"Brand visual auto-capture failed for {company_id}: {e}")

            # Brand strategy AFTER crawl/knowledge - demand gen and every writer read this.
            # Measured: Nucleo onboard crawled knowledge fine but brand_profile stayed empty,
            # so positioning decisions had nothing real to stand on.
            try:
                cls._ensure_brand_strategy(company_id, competitors=names)
            except Exception as e:
                log.warning(f"Brand strategy auto-kickoff failed for {company_id}: {e}")

            # The buyer, after the strategy it reasons from: who this is for, what they
            # cannot do themselves and why they would choose it. Every writer and the
            # designer read it - see product_understanding_service.
            try:
                from app.services.company.product_understanding_service import derive
                derive(company_id)
            except Exception as e:
                log.warning(f"Product understanding failed for {company_id}: {e}")

            # Named nobody? Then the strategy just written has no rivals in it - the
            # strategist refuses to invent them, correctly, so the gap is real and the
            # founder is the only one who can close it. Recorded as an open question
            # rather than asked here: it then rides in Alex's context every turn until
            # answered, and answering it triggers the crawl (see competitor_intake).
            if not names:
                try:
                    from app.services.content.competitor_intake import ask_for_competitors
                    ask_for_competitors(company_id)
                except Exception as e:
                    log.warning(f"Competitor ask failed for {company_id}: {e}")

            # Research may finish after the department-install hook. Queue the same
            # durable setup job so the five documents inherit the completed evidence.
            from app.services.departments.marketing_setup import enqueue
            enqueue(company_id)

        with cls._work_lock:
            if company_id in cls._research_running:
                log.info(f"Profile research already running for {company_id} - reuse")
                return
            cls._research_running.add(company_id)

        def guarded_run() -> None:
            try:
                with cls._profile_lock(company_id):
                    research()
                    # Marketing can have been installed while the signup crawl ran.
                    # Its voice must use the strategy that just landed, rather than race it.
                    try:
                        departments = DepartmentRepository().get_by_company(company_id) or []
                        if any(str(d.get("name") or "").strip().lower() == "marketing"
                               for d in departments):
                            cls._ensure_brand_voice(company_id)
                    except Exception as e:
                        log.warning(f"Post-research brand voice failed for {company_id}: {e}")
            finally:
                with cls._work_lock:
                    cls._research_running.discard(company_id)
                # THE WELCOME WAITS FOR THIS, SO THIS IS WHAT RELEASES IT. The email is held
                # while the site is still being read, and the only other attempt is when
                # onboarding completes - so a founder who clicked Launch inside the first
                # hundred seconds was held at that one attempt and never written to at all.
                # In `finally` because a crawl that dies is still a crawl that is over.
                # The durable completion/sent flags are read again now the evidence has
                # landed, and a send that fails for a moment is tried again.
                cls()._send_welcome_with_retry(company_id, research_done=True)

        try:
            threading.Thread(target=guarded_run, daemon=True).start()
        except Exception as e:
            with cls._work_lock:
                cls._research_running.discard(company_id)
            # The company, membership and active workspace have already been saved.
            # A failed background launch must not turn that success into a failed signup.
            log.warning(f"Profile research could not be scheduled for {company_id}: {e}")

    @classmethod
    def _kickoff_brand_voice(cls, company_id: str) -> None:
        def run() -> None:
            with cls._profile_lock(company_id):
                with cls._work_lock:
                    if company_id in cls._research_running:
                        return  # The research pass writes it once strategy is ready.
                cls._ensure_brand_voice(company_id)
        try:
            threading.Thread(target=run, daemon=True).start()
        except Exception as e:
            log.warning(f"Brand voice could not be scheduled for {company_id}: {e}")

    @staticmethod
    def _ensure_brand_voice(company_id: str, *, force: bool = False) -> dict:
        """Write the brand voice guide once, if there isn't one.

        The companion to `_ensure_brand_strategy`, and it was the missing half. Strategy
        says what category we are in and what we claim; voice says how that sounds. Both
        are read by the same writers on the same call, and only one of them was ever
        created without being asked for.

        Existence is checked with the SAME memory search the writers use, so "already on
        file" here means exactly what "found it" means to them - a guide that exists but
        does not answer their query would be no guide at all.
        """
        import uuid
        from app.agents.marketing.brand_voice_specialist import BrandVoiceSpecialist

        node = {
            "id": str(uuid.uuid4()),
            "role": "brand_voice_specialist",
            "name": "Skylar",
            "department_id": None,
            "system_prompt": "",
            "field": "brand voice",
        }
        skylar = BrandVoiceSpecialist(company_id, node)
        if not force:
            try:
                from app.agents.marketing.brand_voice_specialist import (
                    BRAND_VOICE_MEMORY_TYPE,
                )
                rows = skylar._memory.search_by_type(
                    company_id, "brand voice guidelines tone",
                    BRAND_VOICE_MEMORY_TYPE, limit=1)
                if rows:
                    log.info(f"Brand voice already on file for {company_id} - skip")
                    return {"ok": True, "skipped": True, "reason": "already_set"}
            except Exception as e:
                log.debug(f"brand voice existence check failed for {company_id}: {e}")

        try:
            # No company_name argument: the name is read from the record. Passing one is
            # how the guide came out titled "Agentr".
            result, _action = skylar._define_voice_guide({})
        except Exception as e:
            log.warning(f"Brand voice auto-write failed for {company_id}: {e}")
            return {"ok": False, "error": str(e)[:160]}

        ok = bool(result.get("success"))
        log.info(f"Brand voice auto-write for {company_id}: "
                 f"{'ok, ' + str(result.get('guidelines_count')) + ' guidelines' if ok else result.get('error')}")
        return {"ok": ok, "guidelines": result.get("guidelines_count")}

    #: How long a reading of a company's own site stays current. Colours and a logo
    #: hardly move; what a company says about itself, and the numbers on its page, move
    #: constantly - and the reading is one act, so its shortest-lived part sets the age.
    _VISUALS_STALE_DAYS = 21

    @classmethod
    def _ensure_brand_visuals(cls, company_id: str, *, website: str,
                              force: bool = False) -> dict:
        """Read the company's visual identity off their own site, once, at signup.

        Strategy says what we claim and voice says how it sounds; this is the third of the
        same kind and it was the one nobody wrote. Without it the teams have the founder's
        words and no idea what their work looks like - so the first images are competent,
        on-palette by accident, and could belong to anyone.

        The capture takes the real logo, the colours the page is actually painted, the
        typeface, the nouns the product is made of and the figures the page publishes,
        then derives the visual vocabulary from them. Nothing here asks the founder
        anything: they typed a URL, and everything else is read.

        Synthetic node, like the strategist above - the identity is company memory, not a
        department artifact, and Marketing is usually not installed yet at signup.
        """
        if not (website or "").strip():
            return {"ok": False, "error": "no website"}
        import uuid
        from app.agents.marketing.creative_designer import CreativeDesigner

        node = {
            "id": str(uuid.uuid4()),
            "role": "creative_designer",
            "name": "Jordan",
            "department_id": None,
            "system_prompt": "",
            "field": "brand visuals",
        }
        jordan = CreativeDesigner(company_id, node)
        # A PRODUCT MOVES, AND A READING DOES NOT. Skipping whenever colours exist meant
        # a company read once at signup was read once forever: the figures on file kept
        # saying seven agents while their own page said six. Colours and a logo rarely
        # change and are not worth re-reading often; what they say about themselves does,
        # so the age of the reading decides.
        ident = jordan._load_brand_identity() or {}
        if not force and ident.get("colors"):
            age = None
            read_on = str((ident.get("facts") or {}).get("read_on") or "")
            if read_on:
                try:
                    from datetime import date
                    y, m, d = (int(x) for x in read_on.split("-"))
                    age = (date.today() - date(y, m, d)).days
                except Exception:
                    age = None
            if age is not None and age <= cls._VISUALS_STALE_DAYS:
                log.info(f"Brand visuals read {age}d ago for {company_id} - skip")
                return {"ok": True, "skipped": True, "reason": "recent"}
            log.info(f"Brand visuals for {company_id} are "
                     f"{'undated' if age is None else str(age) + 'd old'} - re-reading")
        try:
            result = jordan._capture_brand_from_site({"url": website})
        except Exception as e:
            log.warning(f"Brand visual capture failed for {company_id}: {e}")
            return {"ok": False, "error": str(e)[:160]}
        first = result[0] if isinstance(result, (list, tuple)) and result else result
        first = first if isinstance(first, dict) else {}
        ok = bool(first.get("success"))
        ident = jordan._load_brand_identity() or {}
        log.info(f"Brand visuals for {company_id}: "
                 f"{'ok' if ok else first.get('error')}, "
                 f"{len(ident.get('terms') or [])} terms, "
                 f"{len(ident.get('visual_vocabulary') or [])} vocabulary pairs")
        return {"ok": ok, "terms": len(ident.get("terms") or []),
                "vocabulary": len(ident.get("visual_vocabulary") or [])}

    @staticmethod
    def _ensure_brand_strategy(
        company_id: str, *, competitors: list | None = None, force: bool = False,
    ) -> dict:
        """Set brand_profile once if missing (or always when force=True).

        Uses a synthetic Brand Strategist node so this works even before Marketing is
        installed - the profile is company-scoped memory, not a department artifact.
        """
        import uuid
        from app.agents.marketing.brand_strategist import BrandStrategist

        node = {
            "id": str(uuid.uuid4()),
            "role": "brand_strategist",
            "name": "Sterling",
            "department_id": None,
            "system_prompt": "",
            "field": "brand strategy",
        }
        strategist = BrandStrategist(company_id, node)
        existing = strategist._recall_brand_profile()
        if (not force) and existing and (
            existing.get("company_positioning") or existing.get("company_category")
        ):
            log.info(f"Brand strategy already on file for {company_id} - skip auto-kickoff")
            return {"ok": True, "skipped": True, "reason": "already_set"}

        names = [str(c).strip() for c in (competitors or []) if str(c).strip()][:4]
        result, action = strategist._set_brand_strategy({
            "competitors": names,
            "notes": (
                "Auto-set at onboarding from the company's own website crawl. "
                "This is the starting strategy writers and demand gen should follow; "
                "refine with the founder if they steer otherwise."
            ),
        })
        ok = bool(result.get("success") or result.get("company_category")
                  or strategist._recall_brand_profile())
        if ok:
            log.info(
                f"Brand strategy auto-set for {company_id}: "
                f"category={result.get('company_category') or action.get('category')}"
            )
        else:
            log.warning(
                f"Brand strategy auto-set returned empty for {company_id}: "
                f"{(result.get('error') or result) if isinstance(result, dict) else result}"
            )
        return {"ok": ok, "result": result, "action": action, "forced": force}

    def get_department_templates(self) -> list:
        """The platform catalog - core teams only (see CORE_DEPARTMENTS)."""
        from app.data.agent_avatars import avatar_slug

        templates = [
            t for t in self._template_repo.get_active_templates()
            if t.get("name") in CORE_DEPARTMENTS
        ]
        # Name each template specialist's portrait so the install card can preview the
        # team's faces, not initials.
        from app.services.departments.modules import describe
        for t in templates:
            for e in t.get("department_template_employees", []) or []:
                e["avatar"] = avatar_slug(e.get("role"), e.get("name"))
            # A department that comes in parts says what the parts are, so the owner can
            # pick them (Marketing; the others install whole).
            parts = describe(t.get("name"), t.get("department_template_employees") or [])
            if parts:
                t["modules"] = parts
            # WHO ACTUALLY ARRIVES. The template lists everyone the catalogue has ever held for a
            # department; an install brings the people its modules name (and none of the retired
            # ones). The card counted the whole template - 28 agents - for a team that installs 17.
            from app.services.departments.modules import keep
            keys = [m["key"] for m in parts] if parts else None
            t["install_roles"] = [e.get("role") for e in keep(
                t.get("name"), t.get("department_template_employees") or [], keys)]
        return templates

    def marketing_modules(self, company_id: str) -> dict:
        """Marketing's modules for this company: which are installed, which can be added."""
        from app.repositories.agent_repository import AgentRepository
        from app.services.departments.modules import describe
        dept = self._marketing_department(company_id)
        template = next((t for t in self.get_department_templates() if t.get("name") == "Marketing"), None)
        if not dept or not template:
            return {"installed": False, "modules": []}
        roles = {(n.get("role") or "").lower() for n in AgentRepository().get_by_department(dept["id"]) or []}
        return {"installed": True, "department_id": dept["id"],
                "modules": describe("Marketing", template.get("department_template_employees") or [], roles)}

    def add_marketing_modules(self, company_id: str, modules: list) -> dict:
        """Add modules to the Marketing team already installed. Nobody there is touched:
        only people the team does not have yet are added, then the reporting lines are
        drawn again (a lead takes its team the moment both are there)."""
        from app.repositories.agent_repository import AgentRepository
        from app.services.departments.modules import MODULES, wanted_roles
        dept = self._marketing_department(company_id)
        template = next((t for t in self.get_department_templates() if t.get("name") == "Marketing"), None)
        if not dept or not template:
            raise BadRequestException("Install Marketing first.")
        asked = [m for m in modules or [] if m in {x["key"] for x in MODULES["Marketing"]}]
        if not asked:
            raise BadRequestException("Pick at least one module to add.")
        roles = wanted_roles("Marketing", asked) or set()
        have = {(n.get("role") or "").lower() for n in AgentRepository().get_by_department(dept["id"]) or []}
        added = []
        for emp in template.get("department_template_employees") or []:
            if emp["role"] in roles and emp["role"].lower() not in have:
                self._dept_employee_repo.create({
                    "department_id": dept["id"], "name": emp["name"], "role": emp["role"],
                    "system_prompt": emp["system_prompt"], "is_active": True})
                added.append(emp["role"])
        if added:
            from app.services.marketing_graph import wire_marketing_hierarchy
            wire_marketing_hierarchy(dept["id"])
            try:
                from app.agents.ceo.agent import _invalidate_snapshot
                _invalidate_snapshot(company_id)
            except Exception:
                pass
        log.info(f"Marketing modules {asked} added for {company_id}: {len(added)} people")
        return {**self.marketing_modules(company_id), "added": added}

    def _marketing_department(self, company_id: str) -> dict | None:
        return next((d for d in (self._dept_repo.get_by_company(company_id) or [])
                     if (d.get("name") or "").strip().lower() == "marketing"
                     and not d.get("is_temporary")), None)

    def install_departments(self, company_id: str, template_ids: list,
                            modules: list | None = None) -> list:
        """`modules` picks the parts of a department that comes in parts (Marketing) and is
        None when no choice was made, which installs everything as it always did."""
        installed = []
        finishing: dict[str, str] = {}   # department id -> template name, wired after we return

        for template_id in template_ids:
            template = self._template_repo.get_template_with_employees(template_id)
            if not template:
                log.warning(f"Template {template_id} not found - skipping")
                continue
            # Only the core catalog is installable from onboarding. A stale template id
            # (from a cached client or an old link) must not resurrect a retired team.
            if template.get("name") not in CORE_DEPARTMENTS:
                log.warning(
                    f"Template '{template.get('name')}' is not a core department - "
                    f"skipping (create it as a custom team instead)"
                )
                continue

            # Idempotent: Install & run clicked twice (or after a partial success) must not
            # hang inventing a second Marketing team - reuse the one already on file.
            existing = next(
                (d for d in (self._dept_repo.get_by_company(company_id) or [])
                 if (d.get("name") or "").strip().lower()
                 == (template.get("name") or "").strip().lower()
                 and not d.get("is_temporary")),
                None,
            )
            if existing:
                log.info(
                    f"Department '{template['name']}' already installed for {company_id} - "
                    f"reusing {existing.get('id')}"
                )
                installed.append(existing)
                if template.get("name") == "Marketing":
                    self._kickoff_brand_voice(company_id)
                continue

            dept = self._dept_repo.create({
                "company_id": company_id,
                "name": template["name"],
                "status": "active",
            })
            from app.services.company import activity_log
            activity_log.record(
                company_id, "department_installed", actor_type="system", actor_name="Agentra",
                entity_type="department", entity_id=dept["id"], entity_title=template["name"],
                department_id=dept["id"],
            )

            from app.services.departments.modules import keep
            self._dept_employee_repo.create_many([
                {
                    "department_id": dept["id"],
                    "name": emp["name"],
                    "role": emp["role"],
                    "system_prompt": emp["system_prompt"],
                    "is_active": True,
                }
                for emp in keep(template["name"], template.get("department_template_employees", []), modules)
            ])

            if template.get("name") == "Marketing":
                # THE VOICE GUIDE IS PART OF INSTALLING MARKETING, not a favour someone
                # has to think to ask for. Every write tool Blake, Quinn, Elliot and the
                # outreach specialist own already searches memory for it on every single
                # piece of copy - four separate callers - and nothing anywhere created
                # it. So the recall came back empty for every company that never happened
                # to ask Skylar directly, and all that copy was written with the strategy
                # half of the brand and none of the voice half.
                #
                # Backgrounded because "Install & run" is waiting on this call to return
                # and a guide is an LLM round trip.
                self._kickoff_brand_voice(company_id)

            # The team EXISTS now; who reports to whom and the shared workflow catalogue follow
            # behind. They were ~70 of the ~100 sequential database calls an install made, which
            # is the minute the founder stared at a spinner on "Continue".
            if template.get("name") in ("Marketing", "Sales", "HR & People"):
                finishing[dept["id"]] = template["name"]

            log.info(f"Installed department '{template['name']}' for company {company_id}")
            installed.append(dept)

        if finishing:
            self._finish_installs_in_background(company_id, finishing)

        if installed:
            if any(d.get('name') == 'Marketing' and d.get("id") not in finishing for d in installed):
                # Reused team: nothing is being wired, so start the foundation now. For a new
                # one it starts when the wiring is done (see _finish_installs).
                from app.services.departments.marketing_setup import enqueue
                enqueue(company_id)
            # Bust Alex's cached company snapshot so newly-installed teams show up
            # immediately (his 120s TTL only self-busts on his own mutations).
            try:
                from app.agents.ceo.agent import _invalidate_snapshot
                _invalidate_snapshot(company_id)
            except Exception:
                pass

        return installed

    @classmethod
    def _finish_installs_in_background(cls, company_id: str, finishing: dict) -> None:
        try:
            threading.Thread(target=cls._finish_installs, args=(company_id, dict(finishing)),
                             daemon=True).start()
        except Exception as e:
            log.warning(f"Install wiring could not be scheduled for {company_id}: {e}")
            cls._finish_installs(company_id, finishing)

    @staticmethod
    def _finish_installs(company_id: str, finishing: dict) -> None:
        """Wire the reporting lines, sync the workflow catalogue, then start the Marketing
        foundation - in that order, because the foundation's specialists are found through the
        graph. Each step is its own try: a failure is logged, and does not strand the rest."""
        from app.services.workflow.workflow_service import WorkflowService
        for dept_id, name in finishing.items():
            try:
                if name == "Marketing":
                    from app.services.marketing_graph import wire_marketing_hierarchy
                    wire_marketing_hierarchy(dept_id)
                    WorkflowService().sync_marketing_templates()
                elif name == "Sales":
                    from app.services.sales_graph import wire_sales_hierarchy
                    wire_sales_hierarchy(dept_id)
                    WorkflowService().sync_sales_templates()
                elif name == "HR & People":
                    from app.services.hr_graph import wire_hr_hierarchy
                    wire_hr_hierarchy(dept_id)
            except Exception as e:
                log.error(f"Wiring {name} ({dept_id}) failed for {company_id}: {type(e).__name__}: {e}")
        if "Marketing" in finishing.values():
            try:
                from app.services.departments.marketing_setup import enqueue
                enqueue(company_id)
            except Exception as e:
                log.error(f"Marketing foundation could not be started for {company_id}: {e}")
        try:
            from app.agents.ceo.agent import _invalidate_snapshot
            _invalidate_snapshot(company_id)
        except Exception:
            pass

    def recommend_departments(
        self,
        company_name: str,
        industries: str,
        company_size: str,
        available_departments: list[str],
    ) -> list[str]:
        """Use the configured primary to rank departments for the company profile.
        Returns a list of department names ordered most-relevant first.
        Falls back to the original order if AI call fails."""
        try:
            prompt = f"""You are an AI business advisor. Given this company profile, rank the available departments from most to least relevant.

Company: {company_name}
Industry/Focus: {industries}
Team Size: {company_size or "unknown"}
Available Departments: {", ".join(available_departments)}

Reason about what this specific company needs first - an early-stage company usually
needs revenue and demand before back-office functions, but judge from the profile,
not a rule of thumb.

Return ONLY a JSON object with a single key "recommended" whose value is EVERY name
from Available Departments (exactly as spelled above), ordered most relevant first:
{{"recommended": [...]}}"""

            from app.agents.ceo.agent import _llm_call_resilient, GROQ_MODEL
            response = _llm_call_resilient(
                model=GROQ_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=300,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content or ""
            data = json.loads(content)
            ranked = data.get("recommended", [])
            # Validate - keep only names that exist in available list
            valid = list(dict.fromkeys(n for n in ranked if n in available_departments))
            # Append any missing ones at end
            missing = [n for n in available_departments if n not in valid]
            return valid + missing
        except Exception as e:
            log.warning(f"Department recommendation failed, using fallback order: {e}")
            return available_departments

    def complete_onboarding(self, company_id: str) -> dict:
        from uuid import UUID
        departments = self._dept_repo.get_by_company(company_id) or []
        if not any(d.get("status", "active") == "active" and not d.get("is_temporary")
                   for d in departments):
            raise BadRequestException("Install at least one active department before finishing setup.")
        updated = self._company_repo.update(UUID(company_id), {"onboarding_completed": True})
        log.info(f"Onboarding completed for company {company_id}")
        from app.services.company import activity_log
        activity_log.record(
            company_id, "onboarding_completed", actor_type="human", actor_name="You",
            entity_type="company", entity_id=company_id, entity_title=(updated or {}).get("name") if isinstance(updated, dict) else None,
        )
        # Everything below is follow-up work - a research re-kick and the welcome email -
        # and none of it is something the founder is waiting to see. It ran inline, so the
        # "Launch dashboard" button sat spinning for as long as a site crawl and an email
        # took. It now runs after the response; the flag above is all the button needs.
        import threading
        threading.Thread(target=self._after_complete, args=(company_id,), daemon=True).start()
        # The founder's first growth plan: the thread opens now (so the dashboard can land
        # them in it), the plan is written in the background once research is in.
        try:
            from app.services.company.growth_plan_service import start as start_growth_plan
            plan_session_id = start_growth_plan(company_id)
            if plan_session_id and isinstance(updated, dict):
                updated = {**updated, "plan_session_id": plan_session_id}
        except Exception as e:
            log.warning(f"growth plan not started for {company_id}: {e}")
        return updated

    def _after_complete(self, company_id: str) -> None:
        # The workspace should wear the company's own mark from the first day: take the logo
        # from its website when nobody has uploaded one. Quiet - a site with no usable logo
        # just keeps Agentra's.
        try:
            from app.services.company import logo_from_website
            logo_from_website.set_from_website(company_id)
        except Exception as e:  # noqa: BLE001
            log.debug(f"website logo skipped for {company_id}: {e}")
        # THE NET UNDER THE SIGNUP THREAD. create_company kicks the research off in a
        # daemon thread, and a deploy or a restart landing in the minute that thread is
        # running used to leave the company permanently without its knowledge sheet, its
        # competitor research and its positioning - silently, with nothing to retry it.
        #
        # This used to re-run brand strategy alone, which was the last of the three and
        # the one that needs the other two to have happened. Now the whole step runs
        # again, and it is gap-aware, so a company that already has everything pays three
        # reads and does no work.
        try:
            company = self._company_repo.find_one(id=company_id) or {}
            cfg = self._search_cfg.get(company_id) or {}
            self._kickoff_profile_research(
                company_id,
                website=(company.get("website") or "").strip(),
                competitors=cfg.get("competitors") or [],
            )
        except Exception as e:
            log.warning(f"Profile research re-kick on complete failed for {company_id}: {e}")
        self._send_welcome_with_retry(company_id)

    def _send_welcome_with_retry(self, company_id: str, attempt: int = 0, *,
                                 research_done: bool = False) -> None:
        if self._send_welcome_once(company_id, research_done=research_done):
            with self._work_lock:
                timer = self._welcome_timers.pop(company_id, None)
            if timer:
                timer.cancel()
            return
        if attempt >= len(self._WELCOME_RETRY_SECONDS):
            log.warning(f"Welcome still pending for {company_id}; completion can retry it")
            return
        with self._work_lock:
            if company_id in self._welcome_timers:
                return

            def retry() -> None:
                with self._work_lock:
                    self._welcome_timers.pop(company_id, None)
                self._send_welcome_with_retry(company_id, attempt + 1,
                                              research_done=research_done)

            timer = threading.Timer(self._WELCOME_RETRY_SECONDS[attempt], retry)
            timer.daemon = True
            self._welcome_timers[company_id] = timer
        try:
            timer.start()
        except Exception as e:
            with self._work_lock:
                self._welcome_timers.pop(company_id, None)
            log.warning(f"Welcome retry could not be scheduled for {company_id}: {e}")

    @classmethod
    def _send_welcome_once(cls, company_id: str, *, research_done: bool = False) -> bool:
        with cls._welcome_lock(company_id):
            return cls._deliver_welcome(company_id, research_done=research_done)

    @staticmethod
    def _deliver_welcome(company_id: str, *, research_done: bool = False) -> bool:
        """The first email, with what was actually read off their site in it.

        Called from two places: when onboarding completes, and when the signup research
        finishes. Whichever comes second sends it - the research alone never does, because
        the founder may still be on the onboarding screens, and completion alone cannot
        while the site is still being read, because the point of this email is what was
        read. Guarded on a flag that is CLAIMED before sending, so the two (and the research
        re-run under completion) can never send it twice.

        Returns whether the welcome is settled - it has gone, or none is due yet. False is
        a welcome still owed, which `_send_welcome_with_retry` comes back for.

        Wrapped whole. Onboarding finishing is the thing that matters here; an email that
        does not send is a log line, never a failed signup.
        """
        try:
            from app.db.client import supabase
            row = (supabase.table("companies")
                   .select("name,owner_id,onboarding_completed,welcome_email_sent")
                   .eq("id", company_id).maybe_single().execute())
            company = (row.data if row else None) or {}
            if company.get("welcome_email_sent") or not company.get("onboarding_completed"):
                # Nothing is due: it has gone, or the owner is still onboarding - completion
                # sends it then, and finds the research done.
                return True

            owner_id = company.get("owner_id")
            if not owner_id:
                log.info(f"welcome email: company {company_id[:8]} has no owner yet")
                return False
            from app.repositories.user_repository import UserRepository
            user = UserRepository().get_by_user_id(owner_id) or {}
            to = (user.get("email") or "").strip()
            if not to:
                return False

            from app.services.company.onboarding_learned_service import learned
            read = learned(company_id)
            status = read.get("status")
            if status == "unknown" or (status == "working" and not research_done):
                # NOTHING TO SAY YET IS A REASON TO WAIT, NOT TO SEND. Mid-crawl the payload
                # is empty, and the whole point of this email is that it is not empty - the
                # research thread sends it when it finishes. "unknown" is the company not
                # being readable just now, which says nothing about what was read.
                log.info(f"welcome email held for {company_id[:8]} - research not ready")
                return False
            if status == "working":
                # The research is over and read nothing - an unreadable site. A plain
                # welcome, not "We read acme.com - here is what we took" over an empty list.
                read = {**read, "site": "", "facts": [], "gaps": []}

            claimed = (supabase.table("companies").update({"welcome_email_sent": True})
                       .eq("id", company_id).eq("welcome_email_sent", False).execute())
            if not (claimed.data if claimed else None):
                return True  # the other caller got there first

            import asyncio
            from app.core.email import send_welcome_email
            sent = asyncio.run(send_welcome_email(
                to,
                (user.get("first_name") or "").strip(),
                company_name=company.get("name") or "",
                learned=read,
                company_id=company_id,
            ))
            if not sent:
                # Released, so the next attempt can try again.
                supabase.table("companies").update(
                    {"welcome_email_sent": False}).eq("id", company_id).execute()
            return bool(sent)
        except Exception as e:
            log.warning(f"welcome email skipped for {company_id}: {e}")
            return False
