import json
from app.repositories.search_config_repository import SearchConfigRepository
from app.repositories.company_repository import CompanyRepository, CompanyMemberRepository
from app.repositories.department_repository import DepartmentRepository, DepartmentEmployeeRepository
from app.repositories.department_template_repository import DepartmentTemplateRepository
from app.repositories.user_repository import UserSessionRepository
from app.repositories.role_repository import RoleRepository
from app.core.exceptions import NotFoundException, BadRequestException
from app.core.groq_client import get_groq
from app.core.logger import get_logger

log = get_logger(__name__)

# The only departments Zavorik AI ships as ready-made teams - each has a curated roster,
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

        import threading

        def run() -> None:
            try:
                from app.agents.ceo.agent import CeoAgent
                agent = CeoAgent(company_id)
            except Exception as e:
                log.warning(f"Profile research could not start for {company_id}: {e}")
                return

            if website:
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
                except Exception as e:
                    log.warning(f"Knowledge sheet failed for {company_id}: {e}")

            for name in names:
                try:
                    result, _ = agent._analyze_competitor({"name": name})
                    if result.get("success"):
                        log.info(f"Competitor researched for {company_id}: {name}")
                    else:
                        log.info(f"Competitor '{name}' not researched: {result.get('error')}")
                except Exception as e:
                    log.warning(f"Competitor auto-research failed for '{name}': {e}")

            # Brand strategy AFTER crawl/knowledge - demand gen and every writer read this.
            # Measured: Nucleo onboard crawled knowledge fine but brand_profile stayed empty,
            # so positioning decisions had nothing real to stand on.
            try:
                cls._ensure_brand_strategy(company_id, competitors=names)
            except Exception as e:
                log.warning(f"Brand strategy auto-kickoff failed for {company_id}: {e}")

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

        threading.Thread(target=run, daemon=True).start()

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
        for t in templates:
            for e in t.get("department_template_employees", []) or []:
                e["avatar"] = avatar_slug(e.get("role"), e.get("name"))
        return templates

    def install_departments(self, company_id: str, template_ids: list) -> list:
        installed = []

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
                continue

            dept = self._dept_repo.create({
                "company_id": company_id,
                "name": template["name"],
                "status": "active",
            })

            for emp in template.get("department_template_employees", []):
                self._dept_employee_repo.create({
                    "department_id": dept["id"],
                    "name": emp["name"],
                    "role": emp["role"],
                    "system_prompt": emp["system_prompt"],
                    "is_active": True,
                })

            if template.get("name") == "Marketing":
                from app.services.marketing_graph import wire_marketing_hierarchy
                from app.services.workflow.workflow_service import WorkflowService
                wire_marketing_hierarchy(dept["id"])
                WorkflowService().sync_marketing_templates()

            if template.get("name") == "Sales":
                from app.services.sales_graph import wire_sales_hierarchy
                from app.services.workflow.workflow_service import WorkflowService
                wire_sales_hierarchy(dept["id"])
                WorkflowService().sync_sales_templates()

            if template.get("name") == "HR & People":
                from app.services.hr_graph import wire_hr_hierarchy
                wire_hr_hierarchy(dept["id"])

            log.info(f"Installed department '{template['name']}' for company {company_id}")
            installed.append(dept)

        if installed:
            # Bust Alex's cached company snapshot so newly-installed teams show up
            # immediately (his 120s TTL only self-busts on his own mutations).
            try:
                from app.agents.ceo.agent import _invalidate_snapshot
                _invalidate_snapshot(company_id)
            except Exception:
                pass

        return installed

    def recommend_departments(
        self,
        company_name: str,
        industries: str,
        company_size: str,
        available_departments: list[str],
    ) -> list[str]:
        """Use Groq to rank department names by relevance for the given company profile.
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

            response = get_groq().chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=300,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content or ""
            data = json.loads(content)
            ranked = data.get("recommended", [])
            # Validate - keep only names that exist in available list
            valid = [n for n in ranked if n in available_departments]
            # Append any missing ones at end
            missing = [n for n in available_departments if n not in valid]
            return valid + missing
        except Exception as e:
            log.warning(f"Groq recommendation failed, using fallback order: {e}")
            return available_departments

    def complete_onboarding(self, company_id: str) -> dict:
        from uuid import UUID
        updated = self._company_repo.update(UUID(company_id), {"onboarding_completed": True})
        log.info(f"Onboarding completed for company {company_id}")
        # Belt-and-suspenders: create_company already kicked research, but if the thread
        # died or Marketing finished before brand strategy landed, finish it here so
        # demand gen is never left without a positioning.
        try:
            company = self._company_repo.find_one(id=company_id) or {}
            cfg = self._search_cfg.get(company_id) or {}
            comps = cfg.get("competitors") or []
            website = (company.get("website") or "").strip()
            if website or comps:
                import threading
                threading.Thread(
                    target=self._ensure_brand_strategy,
                    args=(company_id,),
                    kwargs={"competitors": comps},
                    daemon=True,
                ).start()
        except Exception as e:
            log.warning(f"Brand strategy re-kick on complete failed for {company_id}: {e}")
        return updated
