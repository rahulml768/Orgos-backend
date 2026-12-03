import re
from uuid import UUID
from app.repositories.company_repository import CompanyRepository
from app.repositories.search_config_repository import SearchConfigRepository
from app.core.exceptions import BadRequestException, NotFoundException
from app.core.logger import get_logger

log = get_logger(__name__)

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")     # the same shape migration 155 checks

_SEARCH_FIELDS = (
    "target_audience", "target_markets", "competitors", "goals",
    "must_include_topics", "must_exclude_topics",
)



# What a logo may be. A data URL of a raster image, small enough to sit in a row and be sent
# with every page load; SVG is left out because it can carry script.
_LOGO_TYPES = ("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")
MAX_LOGO_CHARS = 300_000


def clean_logo(value) -> str | None:
    """The logo to store, None to remove it. Raises for anything that is not a small image."""
    raw = (value or "").strip() if isinstance(value, str) else ""
    if not raw:
        return None
    if not raw.startswith(_LOGO_TYPES):
        raise BadRequestException("The logo must be a PNG, JPG or WebP image.")
    if len(raw) > MAX_LOGO_CHARS:
        raise BadRequestException("That logo is too large. Use a smaller image.")
    return raw

#: Where the company already posts, and two answers from signup (migration 145).
PRESENCE_FIELDS = ("linkedin_url", "x_handle", "heard_about", "marketing_tools")


def save_presence(repo, company_id: str, data: dict) -> dict | None:
    """Write the presence fields that were sent; an empty value clears one.

    Its own update, like the logo's: until migration 145 has run these columns do not exist,
    and optional answers must not take the name and the rest of the profile - or a new
    company - down with them. Returns the updated row, or None when nothing was written."""
    fields = {k: (data[k] or None) for k in PRESENCE_FIELDS if k in data and data[k] is not None}
    if not fields:
        return None
    try:
        return repo.update(UUID(company_id), fields)
    except Exception as e:
        log.warning(f"presence fields not saved for {company_id} (migration 145 run?): {e}")
        return None


class CompanyService:

    def __init__(self):
        self._company_repo = CompanyRepository()
        self._search_cfg = SearchConfigRepository()

    def _search_payload(self, data: dict) -> dict:
        out = {}
        for k in _SEARCH_FIELDS:
            if k in data and data[k] is not None:
                out[k] = data[k]
        return out

    def _merge_profile(self, company: dict, search_cfg: dict | None) -> dict:
        cfg = search_cfg or {}
        return {
            "id": company.get("id"),
            "name": company.get("name"),
            # The company's public address (careers page). Null until something of this
            # company's is actually published.
            "public_slug": company.get("public_slug"),
            "website": company.get("website"),
            "industry": company.get("industry"),
            "description": company.get("description"),
            "company_size": company.get("company_size"),
            "knowledge": company.get("knowledge"),
            # Returned as well as saved. Without it the settings screen loads an empty
            # timezone over a company that has one, and the next save writes that emptiness
            # back - a field that silently forgets what it was told is worse than one that
            # was never offered.
            "timezone": company.get("timezone"),
            "logo_url": company.get("logo_url"),
            "updates_email": company.get("updates_email"),     # returned, so a save never blanks it
            "linkedin_url": company.get("linkedin_url"),
            "x_handle": company.get("x_handle"),
            "heard_about": company.get("heard_about"),
            "marketing_tools": company.get("marketing_tools") or [],
            "onboarding_completed": company.get("onboarding_completed"),
            "created_at": company.get("created_at"),
            "target_audience": cfg.get("target_audience") or [],
            "target_markets": cfg.get("target_markets") or [],
            "competitors": cfg.get("competitors") or [],
            "goals": cfg.get("goals") or [],
        }

    def get_profile(self, company_id: str) -> dict:
        company = self._company_repo.get_by_id(UUID(company_id))
        if not company:
            raise NotFoundException("Company not found")
        cfg = self._search_cfg.get(company_id)
        return self._merge_profile(company, cfg)

    def save_profile(self, company_id: str, data: dict) -> dict:
        company = self._company_repo.get_by_id(UUID(company_id))
        if not company:
            raise NotFoundException("Company not found")

        company_update = {}
        # `timezone` is in this list, not only in the sign-up payload: a founder who moves,
        # or who signed up from an airport, has to be able to correct it - and until it is
        # here the settings screen would accept the change and silently drop it.
        for k in ("name", "website", "industry", "description", "company_size", "knowledge",
                  "timezone"):
            if k in data and data[k] is not None:
                company_update[k] = data[k]

        if company_update:
            company = self._company_repo.update(UUID(company_id), company_update)

        company = save_presence(self._company_repo, company_id, data) or company

        if "logo_url" in data:
            # Its own update: until migration 139 has run the column does not exist, and that
            # must not take the name and the rest of the profile down with it.
            logo = clean_logo(data["logo_url"])
            try:
                company = self._company_repo.update(UUID(company_id), {"logo_url": logo}) or company
            except Exception as e:
                log.warning(f"logo not saved for {company_id}: {e}")
                raise BadRequestException("Logos are not available yet - try again shortly.")

        if "updates_email" in data:
            company = self._save_updates_email(company_id, company, data["updates_email"]) or company

        search_update = self._search_payload(data)
        if search_update:
            self._search_cfg.upsert(company_id, search_update)

        cfg = self._search_cfg.get(company_id)
        log.info(f"Company profile updated: {company_id}")
        return self._merge_profile(company, cfg)

    def _save_updates_email(self, company_id: str, company: dict, value) -> dict | None:
        """Validated, and its own update so a database without migration 155 fails only this field."""
        address = " ".join(str(value or "").split()).lower()
        if address == str((company or {}).get("updates_email") or "").lower():
            return None                                   # unchanged: nothing to write
        if address and (len(address) > 254 or not _EMAIL.match(address)):
            raise BadRequestException("That doesn't look like an email address.")
        try:
            return self._company_repo.update(UUID(company_id), {"updates_email": address or None})
        except Exception as e:
            log.warning(f"updates email not saved for {company_id}: {e}")
            raise BadRequestException("A separate updates email is not available yet - try again shortly.")

    def get_guardrails(self, company_id: str) -> dict:
        from app.services.company.guardrail_service import GuardrailService
        return GuardrailService().get_guardrails(company_id)

    def save_guardrails(self, company_id: str, data: dict) -> dict:
        from app.services.company.guardrail_service import GuardrailService
        updates = {k: v for k, v in data.items() if v is not None}
        return GuardrailService().save_guardrails(company_id, updates)
