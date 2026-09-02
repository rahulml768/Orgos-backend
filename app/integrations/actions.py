"""
Our names for the things we do, and what each vendor calls them.

The 107 hardcoded strings are the real cost of changing integrations backend. Not the HTTP
calls - those are one file - but `"gmail-send-email"` written into an agent, a service, an
approval handler. That string is Pipedream's vocabulary; Composio spells the same act
`GMAIL_SEND_EMAIL`, and no interface can translate between them by reasoning. Somebody has
to say which is which, once, here.

So a caller should ask for a CAPABILITY - `email.send` - and this decides what that means
for whichever backend is running. Capabilities are named for what the company wants done,
not for the app that happens to do it, because that is the part that doesn't change when
the vendor does.

MIGRATION, deliberately: `resolve()` passes an unrecognised name straight through. Every
existing call site keeps working untouched, on Pipedream, today - they are already sending
Pipedream ids and Pipedream still receives Pipedream ids. Call sites move to capabilities
one at a time, and only the ones that have moved gain the ability to run on Composio.

WHY NOT DERIVE IT: `gmail-send-email` → `GMAIL_SEND_EMAIL` is a tempting three-line
transform and it is wrong often enough to be dangerous - vendors disagree on more than
punctuation (list vs search, message vs email, create vs add). A guessed slug fails as
"tool not found" at the moment a founder presses send, so an unmapped capability refuses
loudly here instead.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: capability → {backend: that backend's action id}
#:
#: Seeded with what the product actually runs rather than everything either vendor offers;
#: a map of 400 rows nobody verified is worse than a short one that is true. Add a row when
#: a call site moves onto capabilities - `unmapped()` tells you which are missing.
#:
#: Every Composio slug below was checked against the live catalogue (each returned 200 from
#: GET /tools/{slug}), because these are exactly the names that cannot be reasoned out -
#: `GOOGLECALENDAR_EVENTS_LIST` and `GOOGLEDRIVE_ADD_FILE_SHARING_PREFERENCE` are not
#: derivable from anything. Verify a new row the same way rather than inferring it.
CAPABILITIES: dict[str, dict[str, str]] = {
    # ── Email ────────────────────────────────────────────────────────────────
    "email.send":            {"pipedream": "gmail-send-email",       "composio": "GMAIL_SEND_EMAIL"},
    "email.find":            {"pipedream": "gmail-find-email",       "composio": "GMAIL_FETCH_EMAILS"},
    # Reply INSIDE the customer's thread rather than starting a new one. Deliberately a
    # separate capability and not a flag on email.send: the two take different arguments
    # and, more importantly, have different powers. reply_to_thread keeps the conversation
    # and cannot set a From address; send can set From and cannot keep the thread. Which
    # one is right is a decision with a rule behind it - see ApprovalService.
    #
    # Pipedream is deliberately absent. It has no equivalent, and `resolve` returning None
    # is what makes a workspace on that backend say so instead of quietly sending a new
    # email that reads, to the customer, as somebody who did not read theirs.
    "email.reply_to_thread": {"composio": "GMAIL_REPLY_TO_THREAD"},
    # The addresses this account may send as. Until this existed the founder was asked -
    # see ReplyIdentityService, whose own docstring recorded that the send-as list "is not
    # mapped as a capability" and that asking was the honest way round it. It is mapped now.
    "email.list_send_as":    {"composio": "GMAIL_LIST_SEND_AS"},
    # Which account a connection actually IS. Asked at connect time, because the row's key
    # is (company, provider, account_ref) and without an identity every Gmail a founder
    # connects lands on the same row - the second one overwriting the first.
    "email.profile":         {"composio": "GMAIL_GET_PROFILE"},
    "email.list_labels":     {"pipedream": "gmail-list-labels",      "composio": "GMAIL_LIST_LABELS"},
    "email.add_label":       {"pipedream": "gmail-add-label-to-email", "composio": "GMAIL_ADD_LABEL_TO_EMAIL"},

    # ── Calendar ─────────────────────────────────────────────────────────────
    "calendar.create_event": {"pipedream": "google_calendar-create-event", "composio": "GOOGLECALENDAR_CREATE_EVENT"},
    "calendar.update_event": {"pipedream": "google_calendar-update-event", "composio": "GOOGLECALENDAR_UPDATE_EVENT"},
    "calendar.delete_event": {"pipedream": "google_calendar-delete-event", "composio": "GOOGLECALENDAR_DELETE_EVENT"},
    "calendar.list_events":  {"pipedream": "google_calendar-list-events",  "composio": "GOOGLECALENDAR_EVENTS_LIST"},

    # ── Social comments ──────────────────────────────────────────────────────
    # Reading a post's comments and replying under one, per platform. Verified against
    # Composio's live /tools listing rather than guessed - INSTAGRAM_REPLY_TO_COMMENT and
    # FACEBOOK_CREATE_COMMENT are not names anything could infer.
    #
    # LinkedIn is deliberately asymmetric: it can REPLY through Composio but has no
    # comment-reading tool there, so reads still go through the Pipedream action the
    # crisis monitor already uses. Pretending otherwise would give a founder a LinkedIn
    # watcher that silently sees nothing.
    "social.read_comments.instagram": {"pipedream": "", "composio": "INSTAGRAM_GET_POST_COMMENTS"},
    "social.reply_comment.instagram": {"pipedream": "", "composio": "INSTAGRAM_REPLY_TO_COMMENT"},
    "social.read_comments.facebook":  {"pipedream": "", "composio": "FACEBOOK_GET_COMMENTS"},
    "social.reply_comment.facebook":  {"pipedream": "", "composio": "FACEBOOK_CREATE_COMMENT"},
    "social.read_posts.instagram":    {"pipedream": "instagram-get-user-media",
                                       "composio": "INSTAGRAM_GET_USER_MEDIA"},
    "social.read_posts.facebook":     {"pipedream": "facebook_pages-get-page-posts",
                                       "composio": "FACEBOOK_GET_PAGE_POSTS"},
    "social.read_comments.linkedin":  {"pipedream": "linkedin-retrieve-comments-shares",
                                       "composio": ""},
    "social.reply_comment.linkedin":  {"pipedream": "linkedin-create-comment",
                                       "composio": "LINKEDIN_CREATE_COMMENT_ON_POST"},

    # Direct messages. Instagram and Facebook only - LinkedIn exposes no messaging tool,
    # so a LinkedIn "DM reply" would be a button that silently does nothing.
    "social.send_dm.instagram":       {"pipedream": "", "composio": "INSTAGRAM_SEND_TEXT_MESSAGE"},
    "social.send_dm.facebook":        {"pipedream": "", "composio": "FACEBOOK_SEND_MESSAGE"},
    "social.list_dms.instagram":      {"pipedream": "", "composio": "INSTAGRAM_LIST_ALL_CONVERSATIONS"},
    "social.list_dms.facebook":       {"pipedream": "", "composio": "FACEBOOK_GET_PAGE_CONVERSATIONS"},
    "social.read_dm.instagram":       {"pipedream": "", "composio": "INSTAGRAM_LIST_ALL_MESSAGES"},
    "social.read_dm.facebook":        {"pipedream": "", "composio": "FACEBOOK_GET_CONVERSATION_MESSAGES"},

    # Mentions - being tagged in someone ELSE's post, which the comment sweep cannot see
    # because it only ever looks at our own posts. LinkedIn has no equivalent tool, so a
    # LinkedIn mention watcher would be a switch that silently sees nothing.
    "social.mentions.instagram":      {"pipedream": "", "composio": "INSTAGRAM_GET_IG_USER_TAGS"},
    "social.mentions.facebook":       {"pipedream": "", "composio": "FACEBOOK_GET_PAGE_TAGGED_POSTS"},

    # Real numbers. These exist, which changes what a performance snapshot is allowed to
    # be: with an account connected there is no reason to print a benchmark template when
    # the platform will hand over what actually happened.
    "social.account_insights.instagram": {"pipedream": "", "composio": "INSTAGRAM_GET_USER_INSIGHTS"},
    "social.post_insights.instagram":    {"pipedream": "", "composio": "INSTAGRAM_GET_POST_INSIGHTS"},
    "social.account_insights.facebook":  {"pipedream": "", "composio": "FACEBOOK_GET_PAGE_INSIGHTS"},
    "social.post_insights.facebook":     {"pipedream": "", "composio": "FACEBOOK_GET_POST_INSIGHTS"},

    # Publishing WITH an image. Instagram is a two-step API - build a media container,
    # then publish it - and text-only publishing does not exist there at all, which is why
    # a text-only social manager could never really post to Instagram.
    "social.create_media.instagram":  {"pipedream": "", "composio": "INSTAGRAM_CREATE_MEDIA_CONTAINER"},
    "social.publish_media.instagram": {"pipedream": "", "composio": "INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH"},
    "social.publish_photo.facebook":  {"pipedream": "", "composio": "FACEBOOK_CREATE_PHOTO_POST"},
    "social.publish_post.facebook":   {"pipedream": "facebook_pages-create-post",
                                       "composio": "FACEBOOK_CREATE_POST"},

    # Moderation. DELETE is the only thing either platform exposes here - there is no
    # hide - so this is wired but never fired automatically. See the service: deleting a
    # real customer's complaint is unrecoverable, and worse than answering it badly.
    "social.delete_comment.instagram": {"pipedream": "", "composio": "INSTAGRAM_DELETE_COMMENT"},
    "social.delete_comment.facebook":  {"pipedream": "", "composio": "FACEBOOK_DELETE_COMMENT"},

    # ── Files ────────────────────────────────────────────────────────────────
    "files.upload":          {"pipedream": "google_drive-upload-file",  "composio": "GOOGLEDRIVE_UPLOAD_FILE"},
    "files.find":            {"pipedream": "google_drive-find-file",    "composio": "GOOGLEDRIVE_FIND_FILE"},
    "files.share":           {"pipedream": "google_drive-share-file",   "composio": "GOOGLEDRIVE_ADD_FILE_SHARING_PREFERENCE"},

    # ── Spreadsheets ─────────────────────────────────────────────────────────
    # Not BATCH_UPDATE: Composio marks that one "(Deprecated)", and it is a
    # spreadsheet-structure call rather than an append. Appending values is its own tool.
    "sheet.append_row":      {"pipedream": "google_sheets-add-single-row",    "composio": "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND"},
    "sheet.append_rows":     {"pipedream": "google_sheets-add-multiple-rows", "composio": "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND"},
}

#: Which toolkit a capability belongs to, per backend. Kept beside the ids because the two
#: vendors also disagree on app naming (`google_calendar` vs `googlecalendar`), and a
#: provider needs the toolkit to find the right connected account.
TOOLKITS: dict[str, dict[str, str]] = {
    "gmail":            {"pipedream": "gmail",            "composio": "gmail"},
    "google_calendar":  {"pipedream": "google_calendar",  "composio": "googlecalendar"},
    "google_drive":     {"pipedream": "google_drive",     "composio": "googledrive"},
    "google_sheets":    {"pipedream": "google_sheets",    "composio": "googlesheets"},
    "slack":            {"pipedream": "slack",            "composio": "slack"},
    "hubspot":          {"pipedream": "hubspot",          "composio": "hubspot"},
    "salesforce":       {"pipedream": "salesforce",       "composio": "salesforce"},
    "linkedin":         {"pipedream": "linkedin",         "composio": "linkedin"},
    "notion":           {"pipedream": "notion",           "composio": "notion"},
    "stripe":           {"pipedream": "stripe",           "composio": "stripe"},
}


#: Pipedream action id -> Composio tool slug. The migration bridge.
#:
#: 175 call sites spell their action the Pipedream way, and rewriting all of them onto
#: capabilities before Composio can run ANYTHING would make the switch one enormous change
#: instead of a gradual one. This table means an untouched call site works on either
#: backend: it sends `gmail-send-email`, and whichever vendor is running gets the name it
#: understands.
#:
#: Capabilities above are still the destination - they are what stops a call site naming a
#: vendor at all. This is the ramp, not the replacement.
#:
#: Every pair below was matched by token overlap and then CONFIRMED to exist with
#: GET /tools/{slug}. Existing is not the same as correct, and the ones that scored well
#: but mean something else were left out on purpose - `gmail-find-email` matched
#: GMAIL_SEND_EMAIL, and quietly mapping a read onto a send is the worst kind of bug this
#: file could ship. Those are in the unmapped list, where they fail loudly instead.
PIPEDREAM_TO_COMPOSIO: dict[str, str] = {
    "airtable_oauth-create-record": "AIRTABLE_CREATE_RECORD",
    "airtable_oauth-delete-record": "AIRTABLE_DELETE_RECORD",
    "airtable_oauth-list-records": "AIRTABLE_LIST_RECORDS",
    "airtable_oauth-update-record": "AIRTABLE_UPDATE_RECORD",
    "apollo_io-add-contacts-to-sequence": "APOLLO_ADD_CONTACTS_TO_SEQUENCE",
    "apollo_io-organization-search": "APOLLO_ORGANIZATION_SEARCH",
    "apollo_io-people-enrichment": "APOLLO_PEOPLE_ENRICHMENT",
    "apollo_io-people-search": "APOLLO_PEOPLE_SEARCH",
    "apollo_io-search-sequences": "APOLLO_SEARCH_SEQUENCES",
    "asana-create-task": "ASANA_CREATE_A_TASK",
    "asana-update-task": "ASANA_UPDATE_A_TASK",
    "dropbox-create-shared-link": "DROPBOX_CREATE_SHARED_LINK",
    "dropbox-upload-file": "DROPBOX_UPLOAD_FILE",
    "facebook_pages-create-photo-post": "FACEBOOK_CREATE_PHOTO_POST",
    "facebook_pages-create-post": "FACEBOOK_CREATE_POST",
    "facebook_pages-get-page-posts": "FACEBOOK_GET_PAGE_POSTS",
    "facebook_pages-get-comments": "FACEBOOK_GET_COMMENTS",
    "facebook_pages-create-comment": "FACEBOOK_CREATE_COMMENT",
    "facebook_pages-get-post-insights": "FACEBOOK_GET_POST_INSIGHTS",
    "gmail-add-label-to-email": "GMAIL_ADD_LABEL_TO_EMAIL",
    "gmail-list-labels": "GMAIL_LIST_LABELS",
    "gmail-send-email": "GMAIL_SEND_EMAIL",
    "google_analytics-list-accounts": "GOOGLE_ANALYTICS_LIST_ACCOUNTS",
    "google_analytics-run-report": "GOOGLE_ANALYTICS_RUN_REPORT",
    "google_calendar-create-event": "GOOGLECALENDAR_CREATE_EVENT",
    "google_calendar-delete-event": "GOOGLECALENDAR_DELETE_EVENT",
    "google_calendar-find-event": "GOOGLECALENDAR_FIND_EVENT",
    "google_calendar-list-events": "GOOGLECALENDAR_EVENTS_LIST",
    "google_calendar-update-event": "GOOGLECALENDAR_UPDATE_EVENT",
    "google_drive-create-folder": "GOOGLEDRIVE_CREATE_FOLDER",
    "google_drive-download-file": "GOOGLEDRIVE_DOWNLOAD_FILE",
    "google_drive-find-file": "GOOGLEDRIVE_FIND_FILE",
    "google_drive-upload-file": "GOOGLEDRIVE_UPLOAD_FILE",
    "google_search_console-inspect-url": "GOOGLE_SEARCH_CONSOLE_INSPECT_URL",
    "google_search_console-list-sitemaps": "GOOGLE_SEARCH_CONSOLE_LIST_SITEMAPS",
    "google_search_console-list-sites": "GOOGLE_SEARCH_CONSOLE_LIST_SITES",
    "google_sheets-update-values": "GOOGLESHEETS_VALUES_UPDATE",
    "google_slides-create-presentation": "GOOGLESLIDES_CREATE_PRESENTATION",
    "hubspot-create-contact": "HUBSPOT_CREATE_CONTACT",
    "hubspot-update-deal": "HUBSPOT_UPDATE_DEAL",
    "instagram-get-user-media": "INSTAGRAM_GET_USER_MEDIA",
    "instagram-get-post-comments": "INSTAGRAM_GET_POST_COMMENTS",
    "instagram-reply-to-comment": "INSTAGRAM_REPLY_TO_COMMENT",
    "intercom-create-contact": "INTERCOM_CREATE_CONTACT",
    "intercom-create-conversation": "INTERCOM_CREATE_CONVERSATION",
    "intercom-reply-to-conversation": "INTERCOM_REPLY_TO_CONVERSATION",
    "intercom-search-contacts": "INTERCOM_SEARCH_CONTACTS",
    "jira-add-comment": "JIRA_ADD_COMMENT",
    "jira-create-issue": "JIRA_CREATE_ISSUE",
    "jira-get-issue": "JIRA_GET_ISSUE",
    "jira-search-issues": "JIRA_SEARCH_ISSUES",
    "mailchimp-get-campaign-report": "MAILCHIMP_GET_CAMPAIGN_REPORT",
    "mailchimp-list-campaigns": "MAILCHIMP_LIST_CAMPAIGNS",
    "mailchimp-search-members": "MAILCHIMP_SEARCH_MEMBERS",
    "mailchimp-send-campaign": "MAILCHIMP_SEND_CAMPAIGN",
    "meta_ads-update-campaign": "METAADS_UPDATE_CAMPAIGN",
    "microsoft_excel-list-worksheets": "EXCEL_LIST_WORKSHEETS",
    "notion-create-page": "NOTION_CREATE_NOTION_PAGE",
    "notion-update-page": "NOTION_UPDATE_PAGE",
    "semrush-backlinks-overview": "SEMRUSH_BACKLINKS_OVERVIEW",
    "shopify-create-product": "SHOPIFY_CREATE_PRODUCT",
    "shopify-update-order": "SHOPIFY_UPDATE_ORDER",
    "slack-send-message": "SLACK_SEND_MESSAGE",
    "stripe-cancel-subscription": "STRIPE_CANCEL_SUBSCRIPTION",
    "stripe-create-customer": "STRIPE_CREATE_CUSTOMER",
    "stripe-create-invoice": "STRIPE_CREATE_INVOICE",
    "stripe-list-subscriptions": "STRIPE_LIST_SUBSCRIPTIONS",
    "tiktok-list-videos": "TIKTOK_LIST_VIDEOS",
    "tiktok-publish-video": "TIKTOK_PUBLISH_VIDEO",
    "tiktok-upload-video": "TIKTOK_UPLOAD_VIDEO",
    "twitter-upload-media": "TWITTER_UPLOAD_MEDIA",
    "zendesk-create-ticket": "ZENDESK_CREATE_ZENDESK_TICKET",
    "zendesk-update-ticket": "ZENDESK_UPDATE_ZENDESK_TICKET",
    "zoom-create-meeting": "ZOOM_CREATE_A_MEETING",
    "zoom-delete-meeting": "ZOOM_DELETE_A_MEETING",
    "zoom-list-meetings": "ZOOM_LIST_MEETINGS",
    "zoom-update-meeting": "ZOOM_UPDATE_A_MEETING",

    # ── Added after reading both catalogues, not from token overlap ──────────
    # Each of these needed a human to look: the names share almost nothing, and the
    # automatic matcher had proposed something wrong for most of them.
    "gmail-find-email": "GMAIL_FETCH_EMAILS",
    "gmail-download-attachment": "GMAIL_GET_ATTACHMENT",
    "google_drive-share-file": "GOOGLEDRIVE_ADD_FILE_SHARING_PREFERENCE",
    "google_sheets-add-single-row": "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND",
    "google_sheets-add-multiple-rows": "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND",
    "google_sheets-clear-cell": "GOOGLESHEETS_CLEAR_VALUES",
    "slack-send-message-to-channel": "SLACK_CHAT_POST_MESSAGE",
    # Instagram publishes in two steps - build a media container, then publish it - so
    # this maps to the first. Unmapped, `instagram-create-photo-post` fell through as an
    # id Composio has never heard of and failed as "tool not found" at the moment a
    # founder pressed approve.
    "instagram-create-photo-post": "INSTAGRAM_POST_IG_USER_MEDIA",
    "linkedin-create-comment": "LINKEDIN_CREATE_COMMENT_ON_POST",
    "linkedin-create-text-post-user": "LINKEDIN_CREATE_LINKED_IN_POST",
    # The same tool, and that was the open question: Pipedream split personal and
    # organisation posts into two actions, so this looked like it had no Composio
    # equivalent and sat in NO_COMPOSIO_EQUIVALENT unmapped. Composio's tool takes an
    # `author` urn matching ^urn:li:(person|organization):…$ and does both - read from
    # its schema, not assumed. Which one a post uses is decided by the author field the
    # publisher sets, never by the action name.
    "linkedin-create-organization-share": "LINKEDIN_CREATE_LINKED_IN_POST",
    "linkedin_ads-get-campaign-analytics": "LINKEDIN_ADS_GET_AD_ANALYTICS",
    "linkedin_ads-list-campaigns": "LINKEDIN_ADS_SEARCH_CAMPAIGNS",
    # Meta reports every level through one insights call; the level is a parameter there,
    # where Pipedream made it three separate actions.
    "meta_ads-get-campaign-insights": "METAADS_GET_INSIGHTS",
    "facebook-developer-app-get-campaign-insights": "METAADS_GET_INSIGHTS",
    "facebook-developer-app-get-ad-account-insights": "METAADS_GET_INSIGHTS",
    "facebook-developer-app-update-campaign": "METAADS_UPDATE_CAMPAIGN",
}

#: Actions that Composio CAN do, but not by renaming - the payload differs too.
#:
#: A name map assumes both vendors take the same props. Mostly true, and false exactly
#: here: Pipedream's `google_ads-pause-campaign` takes a campaign id, while Composio's
#: GOOGLEADS_MUTATE_CAMPAIGNS takes an operations array, and its reporting is a GAQL query
#: string rather than a campaign id. Mapping the name alone would send the right tool the
#: wrong body and fail at the moment somebody pauses a live campaign.
#:
#: Listed rather than mapped so the gap is visible instead of being discovered in
#: production. Each needs a small translator on the way in - work, but bounded work.
NEEDS_PROP_TRANSLATION: dict[str, str] = {
    "google_ads-list-campaigns": "GOOGLEADS_SEARCH_STREAM_GAQL",
    "google_ads-get-campaign-metrics": "GOOGLEADS_SEARCH_STREAM_GAQL",
    "google_ads-get-campaign-performance": "GOOGLEADS_SEARCH_STREAM_GAQL",
    "google_ads-pause-campaign": "GOOGLEADS_MUTATE_CAMPAIGNS",
    "google_ads-update-campaign": "GOOGLEADS_MUTATE_CAMPAIGNS",
    "linkedin_ads-update-campaign": "LINKEDIN_ADS_SEARCH_CAMPAIGNS",
}

#: Actions with no Composio equivalent at all. Checked, not assumed.
#:
#: TikTok is the real one: Composio's `tiktok` toolkit is content only - nine tools, all
#: about videos - and no TikTok Ads toolkit exists under any name tried. Anything here
#: keeps a Pipedream connection or loses the feature; there is no third option.
NO_COMPOSIO_EQUIVALENT: frozenset[str] = frozenset({
    "tiktok-get-ad-metrics",
    "tiktok-list-campaigns",
    "tiktok-update-ad-status",
    "linkedin-retrieve-comments-shares",
    "gmail-update-signature",
})


def is_capability(action: str) -> bool:
    """Ours, or a vendor's? Capabilities are the only names with a dot in them."""
    return "." in (action or "")


def _is_composio_slug(action: str) -> bool:
    """Composio spells tools in SCREAMING_SNAKE, Pipedream in lower-kebab. The shapes never
    collide, so which vendor a bare id belongs to is readable without a lookup."""
    return bool(action) and action.upper() == action and "-" not in action


def resolve(action: str, backend: str) -> str | None:
    """The id `backend` understands for `action`.

    Three kinds of name arrive here, and only one of them is ours:

      a capability (`email.send`)   - translated per backend
      a Pipedream id               - passes through on Pipedream, translated for Composio
      a Composio slug              - passes through on Composio

    None means "this backend cannot run that", so the caller can say so instead of sending
    a name that does not exist and reading the vendor's 404 back to a founder.
    """
    if not action:
        return None

    if is_capability(action):
        mapped = CAPABILITIES.get(action, {}).get(backend)
        if not mapped:
            log.warning(f"capability '{action}' has no mapping for {backend}")
        return mapped

    if backend == "pipedream":
        # Already Pipedream's own vocabulary - and a Composio slug has no meaning here.
        return None if _is_composio_slug(action) else action

    if backend == "composio":
        if _is_composio_slug(action):
            return action
        mapped = PIPEDREAM_TO_COMPOSIO.get(action)
        if mapped:
            return mapped
        # Say WHICH kind of gap it is. "Not mapped" sends someone hunting for a missing
        # row; "the payload differs" and "Composio doesn't have this" are different
        # problems with different fixes, and both are already known.
        if action in NEEDS_PROP_TRANSLATION:
            log.warning(f"'{action}' maps to {NEEDS_PROP_TRANSLATION[action]} but its "
                        f"arguments differ - needs a translator before it can run")
        elif action in NO_COMPOSIO_EQUIVALENT:
            log.warning(f"'{action}' has no Composio equivalent - this one stays on "
                        f"Pipedream")
        else:
            log.warning(f"'{action}' has no Composio equivalent mapped")
        return None

    return action


def toolkit(provider: str, backend: str) -> str:
    """What `backend` calls the app we call `provider`.

    Pipedream's fullest list of these still lives beside its executor as
    `PROVIDER_APP_PROP` (it doubles as the component prop name there). It is consulted
    rather than copied - two lists of the same fact drift - but only from inside this
    module, so nothing outside the integrations package imports a Pipedream table to
    answer a question that isn't about Pipedream.
    """
    known = TOOLKITS.get(provider, {}).get(backend)
    if known:
        return known
    if backend == "pipedream":
        try:
            from app.services.integrations.integration_action_service import PROVIDER_APP_PROP
            return PROVIDER_APP_PROP.get(provider, provider)
        except Exception:
            return provider
    return provider


def known_providers() -> set[str]:
    """Every provider the product can connect or run, whatever backend does it.

    Asked by the agents to refuse a tool for something we have no integration with at all.
    That is a catalogue question, not a Pipedream one - it used to be answered by importing
    Pipedream's prop table into `agents/base.py`, which meant a second backend would have
    silently narrowed what Alex believed existed.
    """
    ids: set[str] = set(TOOLKITS)
    try:
        from app.data.integration_catalog import CONNECTOR_CATALOG
        ids |= {c.get("id") for c in CONNECTOR_CATALOG if c.get("id")}
    except Exception as e:
        log.debug(f"catalog unavailable for known_providers: {e}")
    try:
        from app.services.integrations.integration_action_service import PROVIDER_APP_PROP
        ids |= set(PROVIDER_APP_PROP)
    except Exception as e:
        log.debug(f"pipedream prop table unavailable for known_providers: {e}")
    return {i for i in ids if i}


def unmapped(backend: str) -> list[str]:
    """Capabilities this backend can't run yet."""
    return sorted(c for c, m in CAPABILITIES.items() if not m.get(backend))


def unmapped_pipedream_actions(action_ids) -> list[str]:
    """Which of these Pipedream ids Composio cannot run - the migration's real to-do list.

    Fed the ids a caller actually uses, it answers the only question that matters before
    switching a workspace over: will anything this company relies on stop working?
    """
    return sorted(a for a in set(action_ids)
                  if not is_capability(a) and a not in PIPEDREAM_TO_COMPOSIO)
