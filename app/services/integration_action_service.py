"""
Integration Action Service - Dynamic Pipedream Executor

Executes ANY Pipedream action for ANY connected tool.
Works for Gmail, Slack, Zoho CRM, HubSpot, Salesforce, Stripe - any provider.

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
from app.core.retry import arun_with_retries

log = get_logger(__name__)


class _TransientActionError(Exception):
    """Wraps a failed-but-retryable Pipedream result so arun_with_retries can
    retry it. Never raised for permanent failures (needs_reconnect / blocked)."""

    def __init__(self, result: dict):
        super().__init__(result.get("error") or "transient action failure")
        self.result = result
PIPEDREAM_API = "https://api.pipedream.com/v1"


#: The names a caller can use to say "send this from THIS address". Kept beside the guard
#: that reads them rather than inside it, so adding a spelling here and forgetting the
#: check is not possible.
_SENDER_KEYS = ("from_address", "from_email", "from", "sender")


def _sender_in(props: dict) -> str:
    """The From address a caller asked for, if any."""
    for key in _SENDER_KEYS:
        value = str((props or {}).get(key) or "").strip()
        if value:
            return value
    return ""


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
    "instagram": "instagram",
    "facebook": "facebook_pages",
    "linkedin": "linkedin",
    "mailchimp": "mailchimp",
    "google_search_console": "google_search_console",
    "google_analytics": "google_analytics",
    "twitter": "twitter",
    "wordpress": "wordpress_com",
    "google_sheets": "google_sheets",
    "google_drive": "google_drive",
    "google_slides": "google_slides",
    "google_calendar": "google_calendar",
    "microsoft_excel": "microsoft_excel",
    "notion": "notion",
    "airtable": "airtable_oauth",
    "trello": "trello",
    "asana": "asana",
    "jira": "jira",
    "zoom": "zoom",
    "dropbox": "dropbox",
    "shopify": "shopify",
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
        *,
        account_ref: str | None = None,
    ) -> dict:
        """
        Dynamically execute any Pipedream action for any connected provider.

        Args:
            company_id:   Company whose integration to use
            provider:     e.g. "gmail", "slack", "zoho_crm", "hubspot"
            action_name:  Pipedream action key e.g. "gmail-send-email"
            props:        Action-specific properties (to, subject, body, etc.)
            account_ref:  Run against THIS account rather than the company's primary.
                          For callers where the account is the decision, not a detail:
                          a reply must leave from the mailbox the customer wrote to, and
                          falling back to the primary would send it from somewhere else
                          and look like it worked. Passing an account that no longer
                          exists is refused rather than substituted. The empty string is
                          the single account connected before multi-account existed, so
                          it means "the default one", not "some account".

        Returns:
            {"success": True, "message": "..."} or {"success": False, "error": "..."}
        """
        from app.utils.provider_utils import resolve_connected_integration, normalize_provider

        provider = normalize_provider(provider)
        if account_ref:
            integration = self._integrations.get_account(company_id, provider, account_ref)
            if not integration or integration.get("status") != "connected":
                label = provider.replace("_", " ").title()
                log.warning(f"{provider} account {account_ref!r} is not connected - refusing "
                            f"to run {action_name} against a different account")
                return {
                    "success": False,
                    "needs_reconnect": True,
                    "provider": provider,
                    "error": f"The {label} account this was meant to run as is no longer "
                             f"connected. Reconnect it and try again.",
                }
        else:
            _, integration = resolve_connected_integration(
                self._integrations, company_id, provider)

        # A workspace connected through a different backend is executed through that
        # backend. Checked here, before any Pipedream-specific work below, because this is
        # the one place every caller in the codebase already funnels through - and because
        # the row's own record of its backend must beat today's default, or flipping the
        # default would re-point live connections at a vendor that has never seen them.
        if integration:
            from app.integrations import registry
            # Connected through OUR own OAuth, not through a backend. Neither vendor has an
            # account id for it, so sending this to one returns "account not found" for a
            # connection the founder can see working - refuse here with something true.
            if registry.is_native(integration):
                label = provider.replace("_", " ").title()
                log.info(f"{provider} is natively connected - not routing to a backend")
                return {
                    "success": False,
                    "error": f"{label} is connected directly, so it can't run this action "
                             f"through the tools layer.",
                    "detail": "native direct_oauth connection",
                }
            backend = registry.backend_for(integration)
            if backend != "pipedream":
                from app.utils.action_permissions import is_action_blocked
                if is_action_blocked(integration, action_name):
                    return {
                        "success": False,
                        "error": f"This action is disabled for {provider.replace('_', ' ')}. "
                                 f"Enable it in Integrations.",
                        "permission": "remove",
                    }
                return await registry.get(backend).execute(
                    company_id, provider, action_name, props, integration=integration)

            # Past here is the Pipedream path, which cannot set a From address: its gmail
            # component takes no such prop, and the prop map below would drop one silently.
            # Silently is the problem. A caller that named a sender did so because sending
            # from a different one is wrong - a reply from an address the customer never
            # wrote to reads as a stranger answering - and Gmail's default is to use the
            # account's primary, which looks like it worked. Refused out loud instead.
            sender = _sender_in(props)
            if sender:
                label = provider.replace("_", " ").title()
                log.warning(f"{provider}: refusing to send as {sender} - this workspace is "
                            f"on Pipedream, which cannot set the From address")
                return {
                    "success": False,
                    "error": f"This {label} account can't send as {sender}. Reconnect "
                             f"{label} so it runs on the current integrations backend, "
                             f"and it will.",
                    "detail": "pipedream backend cannot set a From address",
                }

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

        # A capability is our vocabulary, not Pipedream's. Translated here, and refused
        # here when this backend has no equivalent - `email.reply_to_thread` is real on
        # Composio and does not exist on Pipedream. Sending the capability name through
        # would post `{"id": "email.reply_to_thread"}` and read Pipedream's 404 back to a
        # founder as though their connection were broken.
        from app.integrations import actions as capabilities
        if capabilities.is_capability(action_name):
            resolved = capabilities.resolve(action_name, "pipedream")
            if not resolved:
                label = provider.replace("_", " ").title()
                return {
                    "success": False,
                    "error": f"{label} can't do that on this workspace's integrations "
                             f"backend. Reconnect it to get the newer one.",
                    "detail": f"capability {action_name} unmapped for pipedream",
                }
            action_name = resolved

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

            async def _attempt():
                r = await self._run_pipedream_action(pd_token, payload, provider, props)
                # needs_reconnect / permission-blocked are permanent - don't retry them.
                if not r.get("success") and not r.get("needs_reconnect") and not r.get("permission"):
                    raise _TransientActionError(r)
                return r

            try:
                result = await arun_with_retries(_attempt, label=f"pipedream action '{action_name}'")
            except _TransientActionError as e:
                result = e.result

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
                        "x-pd-environment": PIPEDREAM_ENVIRONMENT,
                    },
                    json=payload,
                )

            if res.status_code >= 400:
                detail = self._parse_error(res)
                log.error(
                    f"Pipedream action error [{action_name}]: {res.status_code} - {detail} "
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
            # Pipedream's own confirmation of what the action did, e.g. "Successfully
            # created a new Post as User". This is the authoritative success signal -
            # many components return no resource id/URN, so callers that need proof the
            # action really ran should look here, not for a URL.
            summary = ((body.get("exports") or {}).get("$summary")
                       if isinstance(body.get("exports"), dict) else None)
            return {
                "success": True,
                "message": self._success_message(provider, action_name, props),
                "summary": summary,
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

        if provider == "instagram":
            aliases = {
                "image_url": "imageUrl", "image": "imageUrl", "media_url": "imageUrl",
                "caption": "caption", "text": "caption", "content": "caption",
                "video_url": "videoUrl", "video": "videoUrl",
                "media_type": "mediaType",
            }
            return _map_aliases(props, aliases)

        if provider == "facebook":
            aliases = {
                "message": "message", "text": "message", "content": "message",
                "link": "link", "url": "link",
                "image_url": "imageUrl", "image": "imageUrl",
                "page_id": "pageId",
            }
            return _map_aliases(props, aliases)

        if provider == "stripe":
            aliases = {
                "customer_id": "customer", "customer": "customer",
                "amount": "amount", "price": "amount",
                "currency": "currency",
                "description": "description", "note": "description",
                "invoice_id": "invoice", "invoice": "invoice",
                "subscription_id": "subscription", "subscription": "subscription",
                "product_id": "product", "product": "product",
                "email": "email",
            }
            return _map_aliases(props, aliases)

        if provider == "zendesk":
            aliases = {
                "subject": "subject", "title": "subject",
                "body": "comment", "message": "comment", "content": "comment", "description": "comment",
                "ticket_id": "ticketId", "ticketid": "ticketId", "id": "ticketId",
                "priority": "priority", "status": "status",
                "requester_email": "requesterEmail", "email": "requesterEmail",
                "assignee_id": "assigneeId",
                "tags": "tags",
            }
            return _map_aliases(props, aliases)

        if provider == "intercom":
            aliases = {
                "message": "body", "content": "body", "text": "body", "body": "body",
                "user_id": "userId", "contact_id": "userId",
                "email": "email",
                "conversation_id": "conversationId",
                "subject": "subject",
                "admin_id": "adminId",
            }
            return _map_aliases(props, aliases)

        if provider == "notion":
            aliases = {
                "title": "title", "name": "title",
                "content": "content", "body": "content", "text": "content",
                "database_id": "databaseId", "database": "databaseId",
                "page_id": "pageId", "page": "pageId",
                "properties": "properties",
                "parent_id": "parentId",
            }
            return _map_aliases(props, aliases)

        if provider == "airtable":
            aliases = {
                "base_id": "baseId", "base": "baseId",
                "table_id": "tableId", "table": "tableId", "table_name": "tableId",
                "record_id": "recordId", "id": "recordId",
                "fields": "fields", "data": "fields", "row": "fields",
            }
            return _map_aliases(props, aliases)

        if provider == "google_drive":
            aliases = {
                "file_id": "fileId", "id": "fileId",
                "name": "name", "filename": "name", "title": "name",
                "folder_id": "folderId", "folder": "folderId",
                "content": "content", "body": "content",
                "mime_type": "mimeType",
            }
            return _map_aliases(props, aliases)

        if provider == "google_calendar":
            aliases = {
                "title": "summary", "name": "summary", "event": "summary", "subject": "summary",
                "description": "description", "body": "description", "notes": "description",
                "start": "start", "start_time": "start", "start_date": "start",
                "end": "end", "end_time": "end", "end_date": "end",
                "attendees": "attendees", "guests": "attendees",
                "location": "location",
                "calendar_id": "calendarId", "calendar": "calendarId",
                "timezone": "timeZone",
            }
            return _map_aliases(props, aliases)

        if provider == "microsoft_excel":
            aliases = {
                "workbook_id": "workbookId", "workbook": "workbookId", "file_id": "workbookId",
                "worksheet": "worksheetName", "sheet": "worksheetName", "sheet_name": "worksheetName",
                "range": "address", "cell_range": "address",
                "values": "values", "rows": "values", "data": "values",
            }
            return _map_aliases(props, aliases)

        if provider == "trello":
            aliases = {
                "name": "name", "title": "name",
                "description": "desc", "body": "desc", "content": "desc",
                "list_id": "idList", "list": "idList",
                "board_id": "idBoard", "board": "idBoard",
                "card_id": "id", "id": "id",
                "due": "due", "due_date": "due",
                "labels": "idLabels",
                "members": "idMembers",
            }
            return _map_aliases(props, aliases)

        if provider == "asana":
            aliases = {
                "name": "name", "title": "name",
                "notes": "notes", "description": "notes", "body": "notes",
                "project_id": "projects", "project": "projects",
                "task_id": "task_gid", "id": "task_gid",
                "assignee": "assignee",
                "due_on": "due_on", "due_date": "due_on",
                "workspace": "workspace",
            }
            return _map_aliases(props, aliases)

        if provider == "jira":
            aliases = {
                "summary": "summary", "title": "summary", "name": "summary",
                "description": "description", "body": "description", "content": "description",
                "project_key": "project", "project": "project",
                "issue_type": "issuetype", "type": "issuetype",
                "issue_id": "issueId", "id": "issueId",
                "assignee": "assignee",
                "priority": "priority",
                "status": "status",
                "labels": "labels",
            }
            return _map_aliases(props, aliases)

        if provider == "zoom":
            aliases = {
                "topic": "topic", "title": "topic", "name": "topic",
                "agenda": "agenda", "description": "agenda",
                "start_time": "start_time", "start": "start_time",
                "duration": "duration",
                "meeting_id": "meetingId", "id": "meetingId",
                "timezone": "timezone",
                "password": "password",
                "type": "type",
            }
            return _map_aliases(props, aliases)

        if provider == "dropbox":
            aliases = {
                "path": "path", "file_path": "path",
                "content": "content", "body": "content",
                "to_path": "toPath", "destination": "toPath",
                "from_path": "fromPath", "source": "fromPath",
                "url": "url",
                "folder": "path",
            }
            return _map_aliases(props, aliases)

        if provider == "shopify":
            aliases = {
                "title": "title", "name": "title",
                "body": "body_html", "description": "body_html", "content": "body_html",
                "price": "price", "cost": "price",
                "quantity": "inventory_quantity",
                "status": "status",
                "order_id": "orderId", "id": "orderId",
                "product_id": "productId",
                "email": "email",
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
                "Live posting is disabled - the Pipedream Connect API isn't enabled on this project. "
                "Go to pipedream.com → your project → Settings → Enable Connect API.",
                False,
            )
        return f"Action failed ({status}). {detail[:120]}", False

    async def access_token(self) -> str:
        """A Pipedream access token, for the one caller that needs to make its own calls.

        Public because google_ads_api_service reaches Google's API directly using
        Pipedream's grant, and it was doing that by calling `_get_pd_token` - another
        service's private method. A cross-service dependency on a private name is invisible
        to whoever refactors it; naming it makes the coupling something you can see.
        """
        return await self._get_pd_token()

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
        if "create-post" in action_name and provider == "instagram":
            return "Post published on Instagram."
        if "create-post" in action_name and provider == "facebook":
            return "Post published on Facebook page."
        if "create-event" in action_name and provider == "google_calendar":
            return f"Event '{props.get('title') or props.get('summary', 'event')}' created in Google Calendar."
        if "upload" in action_name and provider == "google_drive":
            return f"File '{props.get('name', 'file')}' uploaded to Google Drive."
        if "create-page" in action_name and provider == "notion":
            return f"Notion page '{props.get('title', 'page')}' created."
        if "create-record" in action_name and provider == "airtable":
            return "Record added to Airtable."
        if "update-record" in action_name and provider == "airtable":
            return "Airtable record updated."
        if "create-card" in action_name and provider == "trello":
            return f"Trello card '{props.get('name', 'card')}' created."
        if "create-task" in action_name and provider == "asana":
            return f"Asana task '{props.get('name', 'task')}' created."
        if "create-issue" in action_name and provider == "jira":
            return f"Jira issue '{props.get('summary', 'issue')}' created."
        if "create-meeting" in action_name and provider == "zoom":
            return f"Zoom meeting '{props.get('topic', 'meeting')}' scheduled."
        if "upload" in action_name and provider == "dropbox":
            return f"File uploaded to Dropbox at {props.get('path', '/')}."
        if "create-product" in action_name and provider == "shopify":
            return f"Shopify product '{props.get('title', 'product')}' created."
        if "create-order" in action_name and provider == "shopify":
            return "Shopify order created."
        if "create-invoice" in action_name and provider == "stripe":
            return "Stripe invoice created."
        if "create-customer" in action_name and provider == "stripe":
            return f"Stripe customer '{props.get('email', 'customer')}' created."
        if "create-ticket" in action_name and provider == "zendesk":
            return f"Zendesk ticket '{props.get('subject', 'ticket')}' created."
        if "create-conversation" in action_name and provider == "intercom":
            return "Intercom conversation started."
        if "add-single-row" in action_name or "update-values" in action_name and provider == "microsoft_excel":
            return "Excel spreadsheet updated."
        label = action_name.replace("-", " ").replace("_", " ").title()
        return f"{label} completed successfully."
