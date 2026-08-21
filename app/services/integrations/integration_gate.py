"""
Dynamic integration gating for DIRECT employee chat (Agent Chat / Discussions).

Alex delegation already checks integrations in ceo_agent - this module is only for
when a founder talks to a specialist 1:1 without going through Alex.
"""

from __future__ import annotations

import re

from app.utils.provider_utils import is_provider_connected

# Platforms that require a live Zavorik AI connection to publish / send / run paid ads.
PUBLISH_PLATFORMS: dict[str, str] = {
    "linkedin": "LinkedIn organic posts",
    "twitter": "Twitter / X",
    "instagram": "Instagram posts",
    "facebook": "Facebook page posts",
    "meta_ads": "Meta Ads (Facebook/Instagram paid)",
    "google_ads": "Google Ads",
    "linkedin_ads": "LinkedIn Ads",
    "tiktok": "TikTok publishing",
    "tiktok_ads": "TikTok Ads",
    "gmail": "Gmail send",
    "mailchimp": "Mailchimp campaigns",
    "wordpress": "WordPress publish",
    "slack": "Slack messages",
    "hubspot": "HubSpot CRM",
    "zoho_crm": "Zoho CRM",
    "google_sheets": "Google Sheets",
    "google_analytics": "Google Analytics",
}

# Fallback when the conversation implies paid/social execution but no platform named.
ROLE_DEFAULT_PLATFORMS: dict[str, list[str]] = {
    "meta_ads_manager": ["meta_ads"],
    "google_ads_manager": ["google_ads"],
    "linkedin_ads_manager": ["linkedin_ads"],
    "tiktok_ads_manager": ["tiktok_ads"],
    "social_manager": ["linkedin", "instagram"],
    "email_ops": ["gmail", "mailchimp"],
    "campaign_manager": ["meta_ads", "google_ads"],
}

_PLATFORM_KEYWORDS: dict[str, tuple[str, ...]] = {
    "linkedin": ("linkedin", "linkdin", "li post"),
    "twitter": ("twitter", "tweet", "x post", "x.com"),
    "instagram": ("instagram", "insta", "ig post", "ig story", "reels"),
    "facebook": ("facebook", "fb post"),
    "tiktok": ("tiktok", "tik tok"),
    "gmail": ("send email", "email blast", "newsletter send", "send out email", "gmail"),
    "mailchimp": ("mailchimp",),
    "slack": ("post to slack", "slack message"),
    "wordpress": ("publish to blog", "post on blog", "wordpress", "go live on site"),
    "hubspot": ("hubspot", "crm contact", "crm deal"),
    "zoho_crm": ("zoho",),
    "google_sheets": ("google sheets", "spreadsheet"),
    "google_analytics": ("google analytics", "ga4"),
    "meta_ads": ("meta ads", "facebook ads", "fb ads", "meta campaign", "instagram ads"),
    "google_ads": ("google ads", "adwords", "google campaign", "search campaign"),
    "linkedin_ads": ("linkedin ads", "sponsored content"),
    "tiktok_ads": ("tiktok ads",),
}

_EXECUTION_INTENT_RE = re.compile(
    r"\b(launch|go\s+live|publish(?:ed)?|upload(?:ed)?|post(?:ed)?\s+(?:it|on|to)|"
    r"send(?:t)?\s+(?:the|it|out)|push\s+live|"
    r"schedule\s+(?:and\s+)?post|email\s+blast|live\s+now|campaign\s+live|"
    r"ads?\s+(?:are\s+)?running|start\s+spending|spend\s+the|sync(?:ed)?\s+to|"
    r"created\s+in\s+(?:crm|hubspot)|deal\s+created|contact\s+added|message\s+sent)\b",
    re.IGNORECASE,
)

_EXECUTION_CLAIM_RE = re.compile(
    r"(campaign\s+is\s+live|is\s+live\s+now|went\s+live|now\s+live|"
    r"launched\s+(?:the|your|it|a)|launching\s+now|i'?ve\s+launched|"
    r"uploaded|posted\s+it|published\s+it|i'?ve\s+posted|i'?ve\s+published|"
    r"email\s+sent|message\s+sent|ads?\s+are\s+running|ads?\s+running|"
    r"pushed\s+live|now\s+running|campaign\s+live|synced\s+to|"
    r"created\s+in\s+(?:crm|hubspot)|deal\s+created|contact\s+added)",
    re.IGNORECASE,
)

_CONFIRM_RE = re.compile(
    r"^(yes|yep|yeah|yup|ok|okay|sure|confirm|confirmed|go\s+ahead|do\s+it|"
    r"approved|proceed|sounds?\s+good|haan|ha|theek|chalo|kar\s+do|bhej\s+do)"
    r"[\s!.,…]*$",
    re.IGNORECASE,
)


def detect_platforms_keyword(text: str) -> set[str]:
    task_lower = (text or "").lower()
    needed: set[str] = set()
    for provider, keywords in _PLATFORM_KEYWORDS.items():
        if any(kw in task_lower for kw in keywords):
            needed.add(provider)
    if re.search(r"\bmeta\b", task_lower):
        needed.add("meta_ads")
    is_ads = any(w in task_lower for w in (
        "campaign", " ads", "advertis", "boost", "paid", "promote", "run ad",
    ))
    if is_ads:
        if any(x in task_lower for x in ("facebook", "instagram", " fb ", "meta")):
            needed.add("meta_ads")
        if "google" in task_lower:
            needed.add("google_ads")
        if "linkedin" in task_lower:
            needed.add("linkedin_ads")
        if "tiktok" in task_lower or "tik tok" in task_lower:
            needed.add("tiktok_ads")
    return needed


def implies_live_launch(text: str) -> bool:
    """True only when the user wants spend/publish to go live - not planning."""
    return bool(_EXECUTION_INTENT_RE.search(text or ""))


def implies_external_execution(text: str) -> bool:
    return implies_live_launch(text)


def infer_required_platforms(text: str, role: str | None = None) -> list[str]:
    """Platforms needed to EXECUTE (not draft) the current conversation turn."""
    if not implies_external_execution(text):
        return []
    needed = detect_platforms_keyword(text)
    role_key = (role or "").lower()
    if not needed and role_key in ROLE_DEFAULT_PLATFORMS:
        needed = set(ROLE_DEFAULT_PLATFORMS[role_key])
    return sorted(p for p in needed if p in PUBLISH_PLATFORMS)


def missing_for_task(repo, company_id: str, text: str, role: str | None = None) -> list[str]:
    return [
        p for p in infer_required_platforms(text, role)
        if not is_provider_connected(repo, company_id, p)
    ]


def platform_label(slug: str) -> str:
    return PUBLISH_PLATFORMS.get(slug, slug.replace("_", " ").title())


def format_integration_block(repo, company_id: str, text: str, role: str | None = None) -> str:
    platforms = infer_required_platforms(text, role)
    lines = [
        "DIRECT CHAT RULE: You are NOT going through Alex - check integrations yourself.",
        "Never claim something was published, sent, launched, synced, or uploaded unless "
        "INTEGRATION STATUS below shows CONNECTED and you have proof from STATUS DATA.",
        "Drafts, plans, and recommendations are fine without a connection.",
    ]
    if platforms:
        lines.append("")
        lines.append("INTEGRATION STATUS for this request (ground truth):")
        for p in platforms:
            state = "CONNECTED" if is_provider_connected(repo, company_id, p) else "NOT CONNECTED"
            suffix = "" if state == "CONNECTED" else " - cannot execute on this platform yet"
            lines.append(f"- {platform_label(p)}: {state}{suffix}")
    return "\n".join(lines)


def block_message(missing: list[str], agent_name: str | None = None) -> str:
    who = agent_name or "I"
    labels = ", ".join(platform_label(p) for p in missing)
    return (
        f"{who} can't run that on the platform yet - {labels} "
        f"{'is' if len(missing) == 1 else 'are'} not connected in Integrations. "
        f"Connect {'it' if len(missing) == 1 else 'them'} first, or ask Alex to delegate "
        f"with a workflow (Alex checks integrations automatically). "
        f"I can still draft the plan/copy while you connect."
    )


def confirmation_block_message(
    missing: list[str],
    agent_name: str | None = None,
    *,
    has_proof: bool = False,
) -> str:
    if missing:
        return block_message(missing, agent_name)
    if not has_proof:
        name = agent_name or "I"
        return (
            f"Got your yes - but nothing is live from {name}'s side yet. "
            f"External actions go through approval before they hit a platform. "
            f"I can prep everything for review - want me to do that?"
        )
    return (
        "Confirmed. Check status or Approvals for what's actually live - "
        "I'm tracking what's in flight."
    )


def sanitize_execution_claim(
    reply: str,
    repo,
    company_id: str,
    conversation_text: str,
    role: str | None,
    *,
    has_proof: bool = False,
) -> str:
    if not reply or not _EXECUTION_CLAIM_RE.search(reply):
        return reply
    if has_proof:
        return reply
    missing = missing_for_task(repo, company_id, conversation_text, role)
    if missing:
        return block_message(missing).replace(
            "can't run that on the platform yet",
            "need to correct myself - that isn't live",
            1,
        )
    return (
        "I need to be clear - nothing has gone live from my side yet. "
        "External actions require the right integration connected plus approval. "
        "I can draft and prep for review."
    )


def is_launch_confirmation(user_message: str, conversation_text: str) -> bool:
    msg = (user_message or "").strip()
    if not msg or not _CONFIRM_RE.match(msg):
        return False
    return implies_live_launch(conversation_text)


def is_confirmation(user_message: str, conversation_text: str) -> bool:
    """Alias - only blocks live launch confirms, not 'yes build my campaign'."""
    return is_launch_confirmation(user_message, conversation_text)
