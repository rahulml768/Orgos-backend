"""
Integration Action Service — Dynamic Pipedream Executor

Executes ANY Pipedream action for ANY connected tool.
Works for Gmail, Slack, Zoho CRM, HubSpot, Salesforce, Stripe — any provider.

Called after user confirms a pending_action in chat.
"""

import httpx
from app.core.config import (
    PIPEDREAM_CLIENT_ID,
    PIPEDREAM_CLIENT_SECRET,
    PIPEDREAM_PROJECT_ID,
    PIPEDREAM_ENVIRONMENT,
)
from app.repositories.integration_repository import IntegrationRepository
from app.core.logger import get_logger

log = get_logger(__name__)
PIPEDREAM_API = "https://api.pipedream.com/v1"


def _map_aliases(props: dict, aliases: dict[str, str]) -> dict:
    result: dict = {}
    for key, value in props.items():
        if value is None or value == "":
            continue
        mapped = aliases.get(key.lower().replace(" ", "_"))
        if mapped:
            result[mapped] = value
        else:
            result[key] = value
    return result

# Pipedream component app prop names (must match component configurable_props)
PROVIDER_APP_PROP: dict[str, str] = {
    "gmail": "gmail",
    "slack": "slack",
    "hubspot": "hubspot",
    "salesforce": "salesforce",
    "stripe": "stripe",
    "google_ads": "google_ads",
    "meta_ads": "facebook_developer_app",
    "linkedin": "linkedin",
    "mailchimp": "mailchimp",
    "google_search_console": "google_search_console",
    "google_analytics": "google_analytics",
    "twitter": "twitter",
    "wordpress": "wordpress_com",
    "google_sheets": "google_sheets",
    "semrush": "semrush",
    "canva": "canva",
    "linkedin_ads": "linkedin_ads",
    "tiktok_ads": "tiktok",
    "tiktok": "tiktok",
    "apollo": "apollo_io",
    "apollo_io": "apollo_io",
    "zendesk": "zendesk",
    "intercom": "intercom",
    "zoho_crm": "zoho_crm",
}


class IntegrationActionService:

    def __init__(self):
        self._integrations = IntegrationRepository()

    async def execute(
        self,
        company_id: str,
        provider: str,
        action_name: str,
        props: dict,
    ) -> dict:
        """
        Dynamically execute any Pipedream action for any connected provider.

        Args:
            company_id:   Company whose integration to use
            provider:     e.g. "gmail", "slack", "zoho_crm", "hubspot"
            action_name:  Pipedream action key e.g. "gmail-send-email"
            props:        Action-specific properties (to, subject, body, etc.)

        Returns:
            {"success": True, "message": "..."} or {"success": False, "error": "..."}
        """
        from app.utils.provider_utils import resolve_connected_integration, normalize_provider

        provider = normalize_provider(provider)
        _, integration = resolve_connected_integration(self._integrations, company_id, provider)
        if not integration:
            provider_label = provider.replace("_", " ").title()
            return {
                "success": False,
                "needs_reconnect": True,
                "provider": provider,
                "error": f"{provider_label} is not connected yet.",
            }

        from app.utils.action_permissions import is_action_blocked
        if is_action_blocked(integration, action_name):
            return {
                "success": False,
                "error": f"This action is disabled for {provider.replace('_', ' ')}. Enable it in Integrations.",
                "permission": "remove",
            }

        connection_id = integration["connection_id"]
        if not connection_id:
            return {
                "success": False,
                "needs_reconnect": True,
                "provider": provider,
                "error": f"{provider.replace('_', ' ').title()} connection is missing. Please reconnect.",
            }

        try:
            pd_token = await self._get_pd_token()
        except Exception as e:
            log.error(f"Failed to get Pipedream token: {e}")
            return {"success": False, "error": "Failed to authenticate with Pipedream."}

        configured_props = self._build_configured_props(provider, connection_id, props)
        external_user_ids = self._resolve_external_user_ids(integration, company_id, provider)

        last_error: dict | None = None
        for external_user_id in external_user_ids:
            payload = {
                "id": action_name,
                "external_user_id": external_user_id,
                "configured_props": configured_props,
            }

            log.info(
                f"Pipedream run: action={action_name} provider={provider} "
                f"external_user={external_user_id} props={list(configured_props.keys())}"
            )

            result = await self._run_pipedream_action(pd_token, payload, provider, props)
            if result.get("success"):
                return result
            last_error = result
            # Only retry on external-user mismatch (legacy connect bug)
            detail = (result.get("detail") or "").lower()
            if result.get("status") != 404 or "external user" not in detail:
                return result

        return last_error or {"success": False, "error": "Action failed. Please try again."}

    async def _run_pipedream_action(
        self, pd_token: str, payload: dict, provider: str, props: dict
    ) -> dict:
        action_name = payload["id"]
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                res = await client.post(
                    f"{PIPEDREAM_API}/connect/{PIPEDREAM_PROJECT_ID}/actions/run",
                    headers={
                        "Authorization": f"Bearer {pd_token}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )

            if res.status_code >= 400:
                detail = self._parse_error(res)
                log.error(
                    f"Pipedream action error [{action_name}]: {res.status_code} — {detail} "
                    f"| payload_keys={list(payload.keys())} "
                    f"| external_user={payload.get('external_user_id','?')} "
                    f"| full_body={res.text[:600]}"
                )
                msg, needs_reconnect = self._friendly_error(provider, res.status_code, detail)
                return {
                    "success": False,
                    "status": res.status_code,
                    "error": msg,
                    "needs_reconnect": needs_reconnect,
                    "provider": provider if needs_reconnect else None,
                    "detail": detail,
                }

            log.info(f"Pipedream action success: action={action_name}")
            body: dict = {}
            try:
                body = res.json() if res.content else {}
            except Exception:
                body = {}
            return {
                "success": True,
                "message": self._success_message(provider, action_name, props),
                "data": body.get("ret") or body.get("data") or body.get("exports") or body,
            }

        except httpx.TimeoutException:
            return {"success": False, "error": "Request timed out. Please try again."}
        except Exception as e:
            log.error(f"IntegrationActionService._run_pipedream_action error: {e}")
            return {"success": False, "error": str(e)}

    def _resolve_external_user_ids(
        self, integration: dict, company_id: str, provider: str
    ) -> list[str]:
        """Build ordered list of external_user_id values to try (handles legacy connect bug)."""
        candidates: list[str] = []
        config = integration.get("config") or {}
        if isinstance(config, dict) and config.get("pipedream_external_user_id"):
            candidates.append(str(config["pipedream_external_user_id"]))
        candidates.append(company_id)
        # Legacy bug: frontend used provider string ("gmail") as externalUserId
        candidates.append(provider)
        if provider == "gmail":
            candidates.append("gmail")

        seen: set[str] = set()
        ordered: list[str] = []
        for c in candidates:
            if c and c not in seen:
                seen.add(c)
                ordered.append(c)
        return ordered

    # ── Private helpers ───────────────────────────────────────────────────────

    def _build_configured_props(
        self, provider: str, connection_id: str, props: dict
    ) -> dict:
        """Build Pipedream configured_props with auth + action fields."""
        app_prop = PROVIDER_APP_PROP.get(provider, provider)
        normalized = self._normalize_props(provider, props)
        return {
            app_prop: {"authProvisionId": connection_id},
            **normalized,
        }

    def _normalize_props(self, provider: str, props: dict) -> dict:
        """Map LLM prop keys to Pipedream component prop names."""
        if not props:
            return props

        if provider == "gmail":
            aliases = {
                "to": "to", "email": "to", "recipient": "to",
                "to_email": "to", "toaddress": "to", "to_address": "to",
                "subject": "subject", "title": "subject",
                "body": "body", "message": "body", "content": "body", "text": "body",
                "cc": "cc", "bcc": "bcc", "bodytype": "bodyType",
            }
            result: dict = {}
            for key, value in props.items():
                if value is None or value == "":
                    continue
                mapped = aliases.get(key.lower().replace(" ", "_"))
                if mapped:
                    result[mapped] = value
            return result

        if provider in ("meta_ads", "google_ads"):
            # Pass through common ads prop aliases (Pipedream components vary).
            aliases = {
                "campaign_id": "campaignId",
                "campaignid": "campaignId",
                "campaign_name": "campaignName",
                "date_preset": "datePreset",
                "date_range": "dateRange",
            }
            result = {}
            for key, value in props.items():
                if value is None or value == "":
                    continue
                k = key.lower().replace(" ", "_")
                out_key = aliases.get(k, key)
                result[out_key] = value
                if k != out_key:
                    result[k] = value
            return result

        if provider == "mailchimp":
            aliases = {
                "list_id": "listId", "listid": "listId", "audience_id": "listId",
                "email": "email_address", "email_address": "email_address",
                "subscriber_email": "email_address",
                "first_name": "merge_fields.FNAME", "last_name": "merge_fields.LNAME",
                "campaign_id": "campaignId", "campaignid": "campaignId",
                "subject": "subject_line", "subject_line": "subject_line",
                "from_name": "from_name", "reply_to": "reply_to",
                "tag": "tags", "tags": "tags",
            }
            result = {}
            for key, value in props.items():
                if value is None or value == "":
                    continue
                mapped = aliases.get(key.lower().replace(" ", "_"))
                if mapped:
                    result[mapped] = value
                else:
                    result[key] = value
            return result

        if provider == "linkedin":
            aliases = {
                "text": "text", "content": "text", "message": "text", "body": "text",
                "post_text": "text", "copy": "text",
                "url": "url", "link": "url", "share_url": "url",
                "image_url": "imageUrl", "image": "imageUrl",
                "organization_id": "organizationId", "company_id": "organizationId",
                "visibility": "visibility",
            }
            result = {}
            for key, value in props.items():
                if value is None or value == "":
                    continue
                mapped = aliases.get(key.lower().replace(" ", "_"))
                if mapped:
                    result[mapped] = value
                else:
                    result[key] = value
            return result

        if provider == "google_search_console":
            aliases = {
                "site": "siteUrl", "site_url": "siteUrl", "property": "siteUrl",
                "url": "inspectionUrl", "inspection_url": "inspectionUrl",
                "start_date": "startDate", "end_date": "endDate",
                "dimensions": "dimensions", "query": "query",
            }
            return _map_aliases(props, aliases)

        if provider == "google_analytics":
            aliases = {
                "property_id": "propertyId", "property": "propertyId",
                "start_date": "startDate", "end_date": "endDate",
                "metrics": "metrics", "dimensions": "dimensions",
            }
            return _map_aliases(props, aliases)

        if provider == "twitter":
            aliases = {
                "text": "text", "content": "text", "message": "text", "tweet": "text",
                "post": "text", "copy": "text",
                "media_id": "mediaId", "media": "mediaId",
                "query": "query",
            }
            return _map_aliases(props, aliases)

        if provider == "wordpress":
            aliases = {
                "title": "title", "content": "content", "body": "content",
                "post_id": "postId", "postid": "postId", "id": "postId",
                "status": "status", "tags": "tags", "categories": "categories",
            }
            return _map_aliases(props, aliases)

        if provider == "google_sheets":
            aliases = {
                "spreadsheet_id": "sheetId", "sheet_id": "sheetId",
                "spreadsheet": "sheetId", "sheet": "sheetId",
                "range": "range", "values": "values", "row": "values",
                "title": "title", "name": "title",
            }
            return _map_aliases(props, aliases)

        if provider == "semrush":
            aliases = {
                "domain": "domain", "url": "domain", "site": "domain",
                "keyword": "keyword", "phrase": "keyword",
                "database": "database", "country": "database",
            }
            return _map_aliases(props, aliases)

        if provider == "canva":
            aliases = {
                "title": "title", "name": "title",
                "template_id": "templateId", "design_id": "designId",
                "format": "format", "type": "type",
            }
            return _map_aliases(props, aliases)

        if provider == "linkedin_ads":
            aliases = {
                "campaign_id": "campaignId", "campaignid": "campaignId",
                "campaign_name": "campaignName", "name": "campaignName",
                "status": "status", "date_preset": "datePreset",
                "start_date": "startDate", "end_date": "endDate",
            }
            return _map_aliases(props, aliases)

        if provider in ("tiktok_ads", "tiktok"):
            aliases = {
                "campaign_id": "campaignId", "campaignid": "campaignId",
                "ad_id": "adId", "status": "status",
                "video_url": "videoUrl", "video": "videoUrl",
                "caption": "caption", "title": "title", "description": "description",
                "privacy_level": "privacyLevel",
            }
            return _map_aliases(props, aliases)

        return {k: v for k, v in props.items() if v is not None and v != ""}

    def _parse_error(self, res: httpx.Response) -> str:
        try:
            data = res.json()
            if isinstance(data, dict):
                return data.get("error") or data.get("message") or res.text[:500]
        except Exception:
            pass
        return res.text[:500]

    def _friendly_error(self, provider: str, status: int, detail: str) -> tuple[str, bool]:
        """Returns (user-facing message, needs_reconnect flag)."""
        label = provider.replace("_", " ").title()
        detail_lower = detail.lower()
        if "external user not found" in detail_lower:
            return f"Your {label} connection has expired.", True
        if "oauth" in detail_lower or "auth" in detail_lower or "token" in detail_lower:
            return f"Your {label} session expired.", True
        if status == 422:
            return f"Could not send via {label}. Check your connection and try again.", True
        if "connect component api not enabled" in detail_lower or (
            status == 403 and "organization" in detail_lower
        ):
            return (
                "Live posting is disabled — the Pipedream Connect API isn't enabled on this project. "
                "Go to pipedream.com → your project → Settings → Enable Connect API.",
                False,
            )
        return f"Action failed ({status}). {detail[:120]}", False

    async def _get_pd_token(self) -> str:
        async with httpx.AsyncClient(timeout=15) as client:
            res = await client.post(
                f"{PIPEDREAM_API}/oauth/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": PIPEDREAM_CLIENT_ID,
                    "client_secret": PIPEDREAM_CLIENT_SECRET,
                },
            )
            res.raise_for_status()
            return res.json()["access_token"]

    def _success_message(self, provider: str, action_name: str, props: dict) -> str:
        """Generate a human-readable success message."""
        if "send-email" in action_name or "send_email" in action_name:
            return f"Email sent to {props.get('to', props.get('email', 'recipient'))}."
        if "send-message" in action_name or "send_message" in action_name:
            return f"Message sent to {props.get('channel', props.get('text', 'channel')[:30])}."
        if "create-lead" in action_name or "create_lead" in action_name:
            name = props.get("Last_Name") or props.get("name") or "lead"
            return f"Lead '{name}' created in {provider.replace('_', ' ').title()}."
        if "create-contact" in action_name or "create_contact" in action_name:
            name = props.get("firstname") or props.get("email") or "contact"
            return f"Contact '{name}' added to {provider.replace('_', ' ').title()}."
        if "create-deal" in action_name or "create_deal" in action_name:
            return f"Deal created in {provider.replace('_', ' ').title()}."
        if "create-ticket" in action_name:
            return f"Ticket created in {provider.replace('_', ' ').title()}."
        if "create-invoice" in action_name:
            return f"Invoice created in Stripe."
        if "create-campaign" in action_name and provider == "mailchimp":
            return f"Email campaign draft created in Mailchimp."
        if "send-campaign" in action_name and provider == "mailchimp":
            return f"Campaign sent via Mailchimp."
        if "add-member" in action_name and provider == "mailchimp":
            return f"Subscriber added to Mailchimp list."
        if "create-share" in action_name or "create-organization-share" in action_name:
            return f"Post published on LinkedIn."
        if "create-image-post" in action_name:
            return f"Image post published on LinkedIn."
        if "create-tweet" in action_name and provider == "twitter":
            return "Post published on X/Twitter."
        if "create-post" in action_name and provider == "wordpress":
            title = props.get("title") or "blog post"
            return f"WordPress post '{title}' saved."
        if "add-single-row" in action_name or "add-multiple-rows" in action_name:
            return "Rows added to Google Sheet."
        if "create-spreadsheet" in action_name and provider == "google_sheets":
            return f"Google Sheet '{props.get('title', 'report')}' created."
        if "create-design" in action_name and provider == "canva":
            return "Canva design created."
        if "export-design" in action_name and provider == "canva":
            return "Canva design exported."
        if "run-report" in action_name and provider == "google_analytics":
            return "Google Analytics report pulled."
        if "query-search-analytics" in action_name:
            return "Search Console analytics retrieved."
        if "get-campaign-analytics" in action_name and provider == "linkedin_ads":
            return "LinkedIn Ads campaign analytics retrieved."
        if "get-ad-metrics" in action_name and provider == "tiktok_ads":
            return "TikTok Ads metrics retrieved."
        if "publish-video" in action_name and provider == "tiktok":
            return "Video published on TikTok."
        if "upload-video" in action_name and provider == "tiktok":
            return "Video uploaded to TikTok."
        label = action_name.replace("-", " ").replace("_", " ").title()
        return f"{label} completed successfully."
