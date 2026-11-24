import os
from dotenv import load_dotenv

load_dotenv()

# Shared secret a sending platform includes when it calls our webhook. A public URL that
# writes rows is a public URL that fills a table; when this is unset the endpoint still
# works, so local testing is not blocked, and the log says it is running open.
SALES_WEBHOOK_SECRET = os.getenv("SALES_WEBHOOK_SECRET", "").strip()

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY")
XAI_API_KEY = os.getenv("XAI_API_KEY")  # xAI Grok
# Qwen (Alibaba DashScope, OpenAI-compatible). Cheap + reliable multi-turn tool calls.
# Get a key at bailian.console.alibabacloud.com. QWEN_MODEL/BASE_URL are overridable.
QWEN_API_KEY = os.getenv("QWEN_API_KEY") or os.getenv("DASHSCOPE_API_KEY")
QWEN_MODEL = os.getenv("QWEN_MODEL", "qwen3-vl-flash").strip()
QWEN_BASE_URL = os.getenv(
    "QWEN_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
).strip()
HF_TOKEN = os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_API_KEY")
# Recraft V3 - the quality tier. Purpose-built for DESIGN (slides, social graphics,
# branded visuals) rather than photos, and it renders legible text, which is the thing
# every general image model mangles on a slide headline. Get a key at recraft.ai.
RECRAFT_API_KEY = os.getenv("RECRAFT_API_KEY")
# Image generation: "recraft" | "huggingface" | "gemini" | "auto".
# auto = Recraft if its key is set (best), else Hugging Face, else Gemini.
IMAGE_PROVIDER = os.getenv("IMAGE_PROVIDER", "auto").strip().lower()

# 0G Compute Router - OpenAI-compatible media generation. Video lives here because no
# other configured provider makes video at all: Jordan could write a storyboard and a
# thumbnail and then had nothing to hand the founder.
ZEROG_API_KEY = os.getenv("ZEROG_API_KEY")
ZEROG_BASE_URL = os.getenv("ZEROG_BASE_URL", "https://router-api.0g.ai/v1").rstrip("/")
ZEROG_VIDEO_MODEL = os.getenv("ZEROG_VIDEO_MODEL", "bytedance/seedance-2.5")
ZEROG_IMAGE_MODEL = os.getenv("ZEROG_IMAGE_MODEL", "z-image-turbo")
#: The same router also serves text models, on a SEPARATE key - a media key answers
#: "model not allowed for this api key" to a chat model. Falls back to the media key for
#: anyone whose single key does both.
ZEROG_LLM_API_KEY = os.getenv("ZEROG_LLM_API_KEY") or ZEROG_API_KEY
#: qwen is the only family on this router that survived the two checks that matter: a
#: small structured call that comes back EMPTY (glm-5.3 and deepseek-v4-pro both spent
#: the whole budget thinking, the documented Cerebras failure) and JSON mode at all
#: (gpt-5.5 rejects it outright).
ZEROG_LLM_MODEL = os.getenv("ZEROG_LLM_MODEL", "qwen3.7-max")
ZEROG_EMBED_MODEL = os.getenv("ZEROG_EMBED_MODEL", "qwen3.7-text-embedding")

# WHICH VECTOR SPACE THE STORED EMBEDDINGS LIVE IN.
#
# Not a preference - a fact about what is already in the database. Cosine similarity
# between vectors from two different models is noise, so flipping this without
# re-embedding every row does not degrade recall, it silently randomises it. Change it
# only together with: py scripts/backfill_embeddings.py --all
EMBED_PROVIDER = os.getenv("EMBED_PROVIDER", "zerog").strip().lower()
#: A second pair of eyes for describe_image. Vision was Gemini-only, so with its
#: credits gone the designer's QA pass judged a placeholder sentence instead of
#: the image it had just made.
ZEROG_VISION_MODEL = os.getenv("ZEROG_VISION_MODEL", "qwen3-vl-30b")
# Recraft style: digital_illustration | vector_illustration | realistic_image | icon
RECRAFT_STYLE = os.getenv("RECRAFT_STYLE", "digital_illustration").strip()
HF_IMAGE_MODEL = os.getenv(
    "HF_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell",
).strip()
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
# Reddit API (free "script" app at reddit.com/prefs/apps). Reddit blocks anonymous
# server requests now, so the analyst's Reddit tools need these; YouTube does not.
REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID")
REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET")
# DataForSEO (dataforseo.com) - real keyword search volume + live SERP for the SEO
# specialist. HTTP Basic auth. Without it, SEO work uses labelled estimates.
DATAFORSEO_LOGIN = os.getenv("DATAFORSEO_LOGIN")
DATAFORSEO_PASSWORD = os.getenv("DATAFORSEO_PASSWORD")
# Slack channels the OrgOS bot posts to. SLACK_NOTIFY_CHANNEL is the default; the rest fall back
# to it when unset, so out of the box everything lands in one channel and teams can split
# them later (e.g. approvals → #approvals, briefings → #daily) without code changes.
SLACK_NOTIFY_CHANNEL = os.getenv("SLACK_NOTIFY_CHANNEL", "general")
SLACK_APPROVALS_CHANNEL = os.getenv("SLACK_APPROVALS_CHANNEL") or SLACK_NOTIFY_CHANNEL
SLACK_WORK_CHANNEL = os.getenv("SLACK_WORK_CHANNEL") or SLACK_NOTIFY_CHANNEL
SLACK_BRIEFING_CHANNEL = os.getenv("SLACK_BRIEFING_CHANNEL") or SLACK_NOTIFY_CHANNEL
SLACK_ALERTS_CHANNEL = os.getenv("SLACK_ALERTS_CHANNEL") or SLACK_NOTIFY_CHANNEL
# Slack app Signing Secret - verifies inbound requests are really from Slack (the
# messaging endpoints are public). From api.slack.com/apps → Basic Info.
SLACK_SIGNING_SECRET = os.getenv("SLACK_SIGNING_SECRET")
# Bot token (xoxb-…), from api.slack.com/apps → OAuth & Permissions → Install to Workspace.
# Slash commands don't need it (they reply via response_url), but Events API messages -
# DMs and @mentions - carry no reply address, so posting back requires the token.
# Scopes: app_mentions:read, im:history, chat:write, reactions:write, users:read.
SLACK_BOT_TOKEN = os.getenv("SLACK_BOT_TOKEN")
# The code-level bot may deliberately carry outbound updates for more than the one company
# used to resolve inbound Slack messages. Keep that permission explicit: owner equality is
# not enough, because one founder can own companies whose teams must never see each other's
# data. Comma-separated company UUIDs; the exactly linked company remains allowed anyway.
SLACK_BOT_OUTBOUND_COMPANY_IDS = frozenset(
    value.strip() for value in os.getenv("SLACK_BOT_OUTBOUND_COMPANY_IDS", "").split(",")
    if value.strip()
)
# ── WhatsApp (Meta Cloud API) ────────────────────────────────────────────────
# App Secret, from developers.facebook.com → your app → Settings → Basic. Verifies that an
# inbound webhook really came from Meta; the endpoint is public, so this is the security
# boundary and the adapter refuses everything without it.
WHATSAPP_APP_SECRET = (os.getenv("WHATSAPP_APP_SECRET") or "").strip()

# Postmark has no inbound signature, so the webhook URL carries these instead. Unset means
# the inbound endpoint refuses everything - a half-configured service must not be an open
# door into someone's workspace.
POSTMARK_INBOUND_USER = (os.getenv("POSTMARK_INBOUND_USER") or "alex").strip()
POSTMARK_INBOUND_SECRET = (os.getenv("POSTMARK_INBOUND_SECRET") or "").strip()
# Permanent access token for a System User with whatsapp_business_messaging. A short-lived
# token from the dashboard works for a day and then looks exactly like a broken integration.
WHATSAPP_ACCESS_TOKEN = (os.getenv("WHATSAPP_ACCESS_TOKEN") or "").strip()
# The business number's id (NOT the phone number itself) - WhatsApp → API Setup.
WHATSAPP_PHONE_NUMBER_ID = (os.getenv("WHATSAPP_PHONE_NUMBER_ID") or "").strip()
# A string you invent, typed into Meta's webhook config. Meta echoes it back on the GET
# handshake that activates the subscription; it proves the URL is ours, nothing more.
WHATSAPP_VERIFY_TOKEN = (os.getenv("WHATSAPP_VERIFY_TOKEN") or "").strip()
# Graph API version. Pinned rather than floating: Meta ships breaking changes per version,
# and "latest" means an integration that breaks on a date nobody chose.
WHATSAPP_API_VERSION = (os.getenv("WHATSAPP_API_VERSION") or "v21.0").strip()
# The WhatsApp Business Account behind the number. Not needed to SEND - only to check
# (and fix) whether this app is subscribed to it, which is the setup step that fails
# with no error anywhere: everything reads as configured and nothing is ever delivered.
WHATSAPP_WABA_ID = (os.getenv("WHATSAPP_WABA_ID") or "").strip()
# Our app's id - Settings → Basic, beside the secret. Not needed to send or receive; it
# exists so a check can prove the app whose webhook and secret we hold is the SAME app the
# WhatsApp account is subscribed to. When two apps are involved, Meta delivers to the other
# one's callback URL and every screen on both sides still reads as correctly configured.
WHATSAPP_APP_ID = (os.getenv("WHATSAPP_APP_ID") or "").strip()
# "grok" (xAI, default), "gemini", "deepseek", "cerebras", or "groq".
# grok/gemini/deepseek/cerebras are the primary (non-Groq) providers;
# Groq is the rate-limit fallback in each case. Grok 4.3 emits native tool calls
# reliably - Gemini leaks them as plain-text `fn(...)` that never executes, so
# it is no longer the default. NOTE: grok needs XAI_API_KEY set in the env.
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "grok").strip().lower()

# Real AI-content detector (replaces the heuristic AI-likeness score when set).
# provider: "gptzero" | "sapling" | "originality" | "zerogpt". Falls back to the internal
# heuristic if unset - and that heuristic CANNOT certify a pass: it grades the same three
# surface traits the humanise prompt is told to optimise, so it under-reports badly
# (measured: 8/100 on text ZeroGPT scored 70.5% AI). Set this if the score must mean
# anything.
AI_DETECTOR_PROVIDER = os.getenv("AI_DETECTOR_PROVIDER", "").strip().lower()
AI_DETECTOR_API_KEY = os.getenv("AI_DETECTOR_API_KEY")


JWT_SECRET = os.getenv("JWT_SECRET", "change-me-in-production-use-long-random-string")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_HOURS = int(os.getenv("JWT_EXPIRE_HOURS", "168"))  # 7 days

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

PIPEDREAM_CLIENT_ID = os.getenv("PIPEDREAM_CLIENT_ID")
PIPEDREAM_CLIENT_SECRET = os.getenv("PIPEDREAM_CLIENT_SECRET")
PIPEDREAM_PROJECT_ID = os.getenv("PIPEDREAM_PROJECT_ID")
PIPEDREAM_ENVIRONMENT = os.getenv("PIPEDREAM_ENVIRONMENT", "development")

# ── Composio (second integrations backend) ───────────────────────────────────
# Which backend NEW connections are made through: "pipedream" | "composio". Existing
# connections ignore this and keep the backend they were connected with - see
# app/integrations/registry.py, which explains why that is not optional.
INTEGRATIONS_BACKEND = (os.getenv("INTEGRATIONS_BACKEND") or "pipedream").strip().lower()
# Project API key, from the Composio dashboard. Sent as `x-api-key`; unlike Pipedream there
# is no client-credentials exchange, so an empty key simply means "this backend is off".
COMPOSIO_API_KEY = (os.getenv("COMPOSIO_API_KEY") or "").strip()
COMPOSIO_BASE_URL = (os.getenv("COMPOSIO_BASE_URL") or "https://backend.composio.dev").strip()
# Where Composio returns the user after the hosted OAuth page. Optional - Composio uses its
# own completion page when this is unset, which is fine until we want them back in the app.
#: Where Composio returns the browser after the hosted OAuth page.
#:
#: Derived from FRONTEND_URL rather than written down, because it MUST be the origin the
#: user started on. The session lives in that origin's localStorage, so a callback pointing
#: at the deployed app after someone connected from localhost lands them on a page with no
#: token - which looks exactly like being logged out, one click after a successful connect.
#:
#: Set explicitly only when the two genuinely differ (a separate callback host).
COMPOSIO_CALLBACK_URL = (
    (os.getenv("COMPOSIO_CALLBACK_URL") or "").strip()
    or f"{os.getenv('FRONTEND_URL', 'http://localhost:3000').rstrip('/')}/integrations"
)


def is_our_origin(origin: str) -> bool:
    """True for an origin the product itself is served from - the allowlist behind every
    place a browser origin becomes part of a redirect or an OAuth pop-up's allowed origins."""
    from urllib.parse import urlparse

    origin = (origin or "").strip().rstrip("/")
    if not origin:
        return False
    try:
        parsed = urlparse(origin)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    allowed_host = (urlparse(FRONTEND_URL).hostname or "").lower()
    return bool(
        host == allowed_host
        or host in ("localhost", "127.0.0.1")
        # Preview deployments, which is where this was found. They are ours, they are
        # short-lived, and connecting from one is a normal part of testing.
        or host.endswith(".vercel.app")
        # Subdomains of the configured site (app.agentra.live and friends), never a host
        # that merely ENDS with the name - "notagentra.live" must not match.
        or (allowed_host and host.endswith(f".{allowed_host}"))
    )


def callback_url_for_origin(origin: str, return_to: str = "") -> str:
    """The callback for someone who started on `origin`, or the configured default.

    The comment above says the callback must be the origin the user started on, and then
    the value above is a single fixed URL - so it is only ever right for whoever happens
    to be on that one host. Reported from the running product: connecting from a Vercel
    preview sent the browser back to the production domain, a different origin, whose
    localStorage has no session. The connection succeeded and the user landed on what
    looks exactly like being logged out.

    `origin` must come from the request's Origin header, which the browser sets and page
    script cannot forge - never from a request body. It is still checked against an
    allowlist, because a callback URL is a redirect target and an unchecked one is an
    open redirect wearing an OAuth flow as a disguise. Anything unrecognised falls back
    to the configured default rather than being refused: a connect that lands on the
    wrong tab is a nuisance, a connect that will not start is a dead product.
    """
    from urllib.parse import quote

    origin = (origin or "").strip().rstrip("/")
    base = f"{origin}/integrations" if is_our_origin(origin) else COMPOSIO_CALLBACK_URL
    nxt = _safe_return_path(return_to)
    return f"{base}?next={quote(nxt, safe='/?&=')}" if nxt else base


def _safe_return_path(path: str) -> str:
    """The in-app page to land on after connecting, or "" if it cannot be trusted.

    Someone who connects Gmail from a chat is mid-sentence: they were drafting an email,
    the connection was the obstacle, and the thing they want next is that draft. Dropping
    them on the integrations page makes them find their way back through a sidebar to a
    thread they have to recognise by its title - which is how a two-click detour becomes
    the moment they give up.

    Relative paths only, and never protocol-relative. "//evil.com" is a path to a browser
    and an origin to a redirect, and it is the whole reason this is a function rather
    than a pass-through.
    """
    path = (path or "").strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return ""
    return path[:512]


def _composio_auth_configs() -> dict:
    """toolkit slug -> Composio auth_config_id, from `gmail:ac_123,slack:ac_456`.

    These are created once in Composio's dashboard (they hold each OAuth app's own
    credentials), so they are configuration rather than something to mint at runtime. A
    toolkit missing from here is not connectable, and says so up front instead of failing
    inside a redirect the founder has already been sent to.
    """
    raw = (os.getenv("COMPOSIO_AUTH_CONFIGS") or "").strip()
    out: dict[str, str] = {}
    for pair in raw.split(","):
        toolkit, _, config_id = pair.partition(":")
        toolkit, config_id = toolkit.strip(), config_id.strip()
        if toolkit and config_id:
            out[toolkit] = config_id
    return out


COMPOSIO_AUTH_CONFIGS = _composio_auth_configs()

# Google Ads API needs a developer token identifying THIS software, on top of each
# customer's OAuth. One token serves every customer - it belongs to Agentra, not to them.
# Obtained from a Google Ads manager account → API Center. A "test access" token only
# works against Google's test accounts; real ad accounts need Basic access.
GOOGLE_ADS_DEVELOPER_TOKEN = (os.getenv("GOOGLE_ADS_DEVELOPER_TOKEN") or "").strip()
GOOGLE_ADS_API_VERSION = os.getenv("GOOGLE_ADS_API_VERSION", "v22").strip()
# Our own OAuth client, from the same Cloud project as the developer token above.
# Pipedream's client cannot be used: Google rejects a developer token paired with an
# OAuth client from a different project.
# Accepts the generic GOOGLE_CLIENT_* names too - one Cloud OAuth client can serve
# several Google APIs, so it is not necessarily Ads-specific.
GOOGLE_ADS_CLIENT_ID = (
    os.getenv("GOOGLE_ADS_CLIENT_ID") or os.getenv("GOOGLE_CLIENT_ID") or ""
).strip()
GOOGLE_ADS_CLIENT_SECRET = (
    os.getenv("GOOGLE_ADS_CLIENT_SECRET") or os.getenv("GOOGLE_CLIENT_SECRET") or ""
).strip()
#: Where THIS backend is reachable from the public internet - the address a provider
#: redirects a browser back to after consent, and therefore not the frontend's address:
#: the callback endpoints live here, not there.
#:
#: One variable rather than one per provider, because the failure it prevents has already
#: happened once: every OAuth redirect defaulted to localhost independently, so deploying
#: without setting each one sent real users' consent back to their own machine, where
#: nothing is listening. A per-provider override still wins when a provider needs a
#: different host.
#: `BACKEND_PUBLIC_URL` is read too because it already existed for the public job feed.
#: Two names for one address is how the feed handed Indeed a localhost URL while OAuth
#: worked fine - the deploy set one of them. One definition, every spelling accepted.
PUBLIC_BACKEND_URL = (
    os.getenv("PUBLIC_BACKEND_URL")
    or os.getenv("BACKEND_PUBLIC_URL")
    or os.getenv("BACKEND_URL")
    or "http://localhost:8000"
).strip().rstrip("/")


def _callback_url(provider: str) -> str:
    return f"{PUBLIC_BACKEND_URL}/api/v1/integrations/{provider}/callback"


GOOGLE_ADS_REDIRECT_URI = (
    os.getenv("GOOGLE_ADS_REDIRECT_URI") or _callback_url("google-ads")
).strip()

# Google Analytics and Search Console, authorised by us (google_site_data_oauth_service) on
# the same Cloud OAuth client as Ads and Calendar. The redirect has NO default on purpose:
# it must be registered on the client in Google Cloud first, so the flow stays off - and
# connecting keeps going through the connector platform - until this is set.
GOOGLE_SITE_DATA_CLIENT_ID = (
    os.getenv("GOOGLE_SITE_DATA_CLIENT_ID") or os.getenv("GOOGLE_CLIENT_ID") or ""
).strip()
GOOGLE_SITE_DATA_CLIENT_SECRET = (
    os.getenv("GOOGLE_SITE_DATA_CLIENT_SECRET") or os.getenv("GOOGLE_CLIENT_SECRET") or ""
).strip()
GOOGLE_SITE_DATA_REDIRECT_URI = (os.getenv("GOOGLE_SITE_DATA_REDIRECT_URI") or "").strip()

# X (Twitter), authorised by us and called directly - not through an integrations
# backend. An OAuth 2.0 client from developer.x.com (type: Web App, confidential), with
# X_REDIRECT_URI registered there as its callback.
X_CLIENT_ID = (os.getenv("X_CLIENT_ID") or os.getenv("TWITTER_CLIENT_ID") or "").strip()
X_CLIENT_SECRET = (os.getenv("X_CLIENT_SECRET") or os.getenv("TWITTER_CLIENT_SECRET")
                   or "").strip()
X_REDIRECT_URI = (os.getenv("X_REDIRECT_URI") or _callback_url("x")).strip()

# Google Calendar is authorised by us rather than through Pipedream for one concrete
# reason: a Meet link only exists if the event is created with conferenceData in the same
# request (conferenceDataVersion=1), and a prebuilt connector that does not expose that
# field cannot produce one at all. Our own client can. It is the same Cloud OAuth client
# as Ads - one client can serve several Google APIs - so only the redirect URI and the
# calendar scope need adding in the console.
GOOGLE_CALENDAR_CLIENT_ID = (
    os.getenv("GOOGLE_CALENDAR_CLIENT_ID") or os.getenv("GOOGLE_CLIENT_ID") or ""
).strip()
GOOGLE_CALENDAR_CLIENT_SECRET = (
    os.getenv("GOOGLE_CALENDAR_CLIENT_SECRET") or os.getenv("GOOGLE_CLIENT_SECRET") or ""
).strip()
GOOGLE_CALENDAR_REDIRECT_URI = (
    os.getenv("GOOGLE_CALENDAR_REDIRECT_URI") or _callback_url("google-calendar")
).strip()

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
# Where replies land. Candidates are written to from this mailbox, so their answers come
# back to it - reading it needs no permission from anybody, because it is ours. The default
# is derived from the SMTP host rather than set separately: the two are the same account,
# and a second setting is a second thing to get wrong.
IMAP_HOST = os.getenv("IMAP_HOST") or SMTP_HOST.replace("smtp.", "imap.", 1)
IMAP_PORT = int(os.getenv("IMAP_PORT", "993"))
# Accept both generic SMTP_* names and the Gmail-specific aliases in .env
SMTP_USER = os.getenv("SMTP_USER") or os.getenv("GMAIL_USER")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD") or os.getenv("GMAIL_APP_PASSWORD")
SMTP_FROM = os.getenv("SMTP_FROM") or os.getenv("GMAIL_USER")
SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME") or os.getenv("SENDER_NAME") or "Agentra"

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")

#: Where this API answers from on the public internet. Job boards fetch the careers feed
#: from here on their own schedule, so it has to be an address they can reach - not the
#: internal one the frontend proxies to. Defaults to localhost, which is correct in
#: development and obviously wrong in production, where the feed URL is copied into a
#: board's settings once and then never looked at again.
#: The same address under its older name. Kept as an alias rather than a second
#: `os.getenv`, so the job feed and the OAuth callbacks can never disagree about where
#: this backend lives.
BACKEND_PUBLIC_URL = PUBLIC_BACKEND_URL

#: Agentra as an MCP server - the link a founder pastes into Claude or ChatGPT as a
#: custom connector (see app/mcp). Off until migration 149 has been run: with the switch
#: on and the tables missing, every connect attempt would fail at the database instead of
#: never being offered.
MCP_SERVER_ENABLED = os.getenv("MCP_SERVER_ENABLED", "").strip().lower() in ("1", "true", "yes")
#: The OAuth issuer is this API's root and the MCP endpoint lives under it. Both are
#: public addresses a client fetches, so they come from the one public-URL setting.
MCP_ISSUER_URL = PUBLIC_BACKEND_URL
MCP_RESOURCE_URL = f"{PUBLIC_BACKEND_URL}/mcp"

CLERK_JWKS_URL = os.getenv(
    "CLERK_JWKS_URL",
    "https://healthy-hedgehog-91.clerk.accounts.dev/.well-known/jwks.json",
)
