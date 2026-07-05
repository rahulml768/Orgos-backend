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

        log.info(f"Company created: {company['id']} by user {user_id}")
        return company

    def get_department_templates(self) -> list:
        return self._template_repo.get_active_templates()

    def install_departments(self, company_id: str, template_ids: list) -> list:
        installed = []

        for template_id in template_ids:
            template = self._template_repo.get_template_with_employees(template_id)
            if not template:
                log.warning(f"Template {template_id} not found — skipping")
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
                from app.services.workflow_service import WorkflowService
                wire_marketing_hierarchy(dept["id"])
                WorkflowService().sync_marketing_templates()

            if template.get("name") == "Sales":
                from app.services.sales_graph import wire_sales_hierarchy
                from app.services.workflow_service import WorkflowService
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
                from app.agents.ceo_agent import _invalidate_snapshot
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

Return ONLY a JSON object with a single key "recommended" whose value is the complete list of department names ordered from most relevant to least relevant for this specific company. Include ALL departments.

Example format: {{"recommended": ["Sales", "Marketing", "Support", "Finance", "HR & People", "Product", "Engineering", "Legal", "Operations"]}}"""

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
            # Validate — keep only names that exist in available list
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
        return updated
