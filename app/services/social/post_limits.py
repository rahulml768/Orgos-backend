"""What THIS account may post, asked of the account rather than assumed.

280 is X's free limit and it was written into the code as if it were X's only limit. On a
Premium account it is not: long posts run to tens of thousands of characters, and a writer
told to fit 280 writes to 280 - so a hardcoded free-tier number quietly became the brief
for a founder who had paid to escape it.

FAIL CLOSED, ALWAYS. The cost of the two mistakes is not symmetrical. Guessing free on a
Premium account costs a shorter post than necessary. Guessing Premium on a free account
produces copy that cannot be published at all, discovered at the moment of posting, after
the founder has approved it. So the higher limit is used ONLY on a positive signal from
the account itself, and anything ambiguous - no answer, an unreadable answer, a provider
that does not expose the field - stays at the free number.

WHAT IS RECORDED IS WHAT WAS SEEN. The detected limit is written to the workspace's
guardrails, where a founder can read it and change it. A limit that silently doubles is
indistinguishable from a bug, and this one decides how long every future post is.
"""
from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: What each platform allows an ordinary account. The floor, and the answer whenever the
#: account cannot be asked.
FREE_LIMITS = {"twitter": 280, "linkedin": 3000, "instagram": 2200, "facebook": 5000}

#: X's long-post ceiling for a paying account. Deliberately not "unlimited": a number a
#: writer can aim at is more use than a promise of room.
PREMIUM_LIMITS = {"twitter": 25000}

#: Fields an X account payload might carry to say it is paying. Several, because the API
#: has renamed this more than once and a single key is a detector with one point of
#: failure. Presence is not enough - the VALUE has to be affirmative, since these come
#: back false on ordinary accounts.
_PREMIUM_FIELDS = ("is_blue_verified", "verified", "subscription", "is_premium")

#: Values that mean "yes, paying". `verified_type` is a string on X; the rest are bools.
_PREMIUM_VALUES = {"blue", "premium", "business", "government", True, "true"}


def detect(company_id: str, platform: str = "twitter") -> dict:
    """Ask the connected account what it is, and return the limit that follows.

    Never raises and never guesses upward. The returned dict always carries `basis` so a
    caller can tell a measured answer from a default - the same distinction the posting
    calendar makes about times, and for the same reason.
    """
    plat = (platform or "").strip().lower()
    free = FREE_LIMITS.get(plat, 280)
    out = {"platform": plat, "limit": free, "basis": "free tier default", "premium": False}

    try:
        from app.repositories.integration_repository import IntegrationRepository
        from app.utils.provider_utils import is_provider_connected
        if not is_provider_connected(IntegrationRepository(), company_id, plat):
            out["basis"] = "not connected"
            return out
    except Exception as e:
        log.debug(f"post limit: connection check failed for {plat}: {e}")
        return out

    account = _account(company_id, plat)
    if not account:
        # Connected but unreadable. That is not evidence of anything, and the free limit
        # is the answer that cannot produce an unpublishable post.
        out["basis"] = "connected, account details unreadable"
        return out

    if _looks_premium(account):
        out.update({"limit": PREMIUM_LIMITS.get(plat, free), "premium": True,
                    "basis": "account reports a paid subscription"})
    else:
        out["basis"] = "account reports no paid subscription"
    return out


def apply(company_id: str, platform: str = "twitter") -> dict:
    """Detect and record, so the number is visible where a founder can change it."""
    found = detect(company_id, platform)
    try:
        from app.services.company.guardrail_service import GuardrailService
        GuardrailService().save_guardrails(
            company_id, {f"post_char_limit_{found['platform']}": found["limit"]})
    except Exception as e:
        log.warning(f"could not record the detected post limit: {e}")
    log.info(f"post limit for {company_id[:8]} {found['platform']}: "
             f"{found['limit']} ({found['basis']})")
    return found


# ── internals ───────────────────────────────────────────────────────────────

def _account(company_id: str, platform: str) -> dict | None:
    """Whatever the provider will tell us about the connected account."""
    import asyncio

    from app.services.integrations.integration_action_service import IntegrationActionService

    for capability in (f"social.account_insights.{platform}",
                       f"social.whoami.{platform}"):
        try:
            res = asyncio.run(IntegrationActionService().execute(
                company_id, platform, capability, {})) or {}
        except Exception as e:
            log.debug(f"post limit: {capability} failed: {e}")
            continue
        data = res.get("data") if isinstance(res, dict) else None
        if isinstance(data, dict) and data:
            return data
        if isinstance(res, dict) and res.get("success") and len(res) > 1:
            return res
    return None


def _looks_premium(account: dict) -> bool:
    """An affirmative answer, nested anywhere in what came back.

    Walks the payload because providers wrap the account differently and a top-level key
    check misses `{"data": {"user": {...}}}` - which is most of them.
    """
    stack = [account]
    seen = 0
    while stack and seen < 400:
        node = stack.pop()
        seen += 1
        if isinstance(node, list):
            stack.extend(node[:50])
            continue
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            k = str(key).lower()
            if k == "verified_type" and str(value).strip().lower() in _PREMIUM_VALUES:
                return True
            if k in _PREMIUM_FIELDS:
                if value is True:
                    return True
                if isinstance(value, str) and value.strip().lower() in _PREMIUM_VALUES:
                    return True
                if isinstance(value, dict) and value:
                    stack.append(value)
            elif isinstance(value, (dict, list)):
                stack.append(value)
    return False
