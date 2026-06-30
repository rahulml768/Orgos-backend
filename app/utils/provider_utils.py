"""Normalize integration provider names (gmail vs google, etc.)."""

# Canonical provider key -> known aliases the model or UI may use
PROVIDER_ALIASES: dict[str, str] = {
    "google": "gmail",
    "google_mail": "gmail",
    "googlemail": "gmail",
    "google_workspace": "gmail",
    "mail": "gmail",
    "email": "gmail",
    "gmail_send": "gmail",
    "x": "twitter",
    "twitter_x": "twitter",
    "ga4": "google_analytics",
    "google_analytics_4": "google_analytics",
    "gsc": "google_search_console",
    "search_console": "google_search_console",
    "sheets": "google_sheets",
    "slides": "google_slides",
    "google_slides": "google_slides",
    "presentation": "google_slides",
    "presentations": "google_slides",
    "wordpress_com": "wordpress",
    "linkedin_ads": "linkedin_ads",
    "linkedin_ad": "linkedin_ads",
    "tiktok_for_business": "tiktok_ads",
}

EMAIL_PROVIDER_KEYS = frozenset({"gmail", "google", "google_mail", "googlemail", "mail", "email"})


def normalize_provider(provider: str) -> str:
    if not provider:
        return provider
    key = provider.lower().strip().replace(" ", "_").replace("-", "_")
    return PROVIDER_ALIASES.get(key, key)


def is_email_provider(provider: str) -> bool:
    key = provider.lower().strip().replace(" ", "_").replace("-", "_")
    return key in EMAIL_PROVIDER_KEYS or "mail" in key or key == "gmail"


def resolve_connected_integration(repo, company_id: str, provider: str) -> tuple[str, dict | None]:
    """
    Resolve a provider name to the canonical key and return the connected row if any.
    Email-related providers fall back to a connected gmail integration.
    """
    canonical = normalize_provider(provider)
    row = repo.get_by_company_and_provider(company_id, canonical)
    if row and row.get("status") == "connected":
        return canonical, row

    if is_email_provider(provider) or is_email_provider(canonical):
        gmail_row = repo.get_by_company_and_provider(company_id, "gmail")
        if gmail_row and gmail_row.get("status") == "connected":
            return "gmail", gmail_row

    return canonical, row if row and row.get("status") == "connected" else None


def is_provider_connected(repo, company_id: str, provider: str) -> bool:
    _, row = resolve_connected_integration(repo, company_id, provider)
    return row is not None
