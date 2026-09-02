"""Which LinkedIn page this company posts from, if any.

A post can be authored by a person or by a company page, and the difference is one field
on the same LinkedIn call: `author`, either `urn:li:person:…` or `urn:li:organization:…`.
Nothing else changes. So this module is not about a second way to publish - it is about
answering one question per company: whose name goes on the post.

WHY IT IS ASKED, NEVER DERIVED. One LinkedIn account can administer several pages: a
brand, an old brand, a client's, a side project. Picking "the first one" or matching on
company name would be right most of the time, and the times it is wrong are not
recoverable - a post that appeared in the wrong followers' feeds has been seen, and
deleting it does not unsee it. So the pages are listed, the founder chooses, and the
choice is stored per company. With exactly one page there is still a choice to confirm,
because "you only administer one page" is a fact about today.

WHAT THIS ALSO ANSWERS. LinkedIn only allows organization posts when the connection
carries `w_organization_social` and the person holds an admin role on the page. Both are
invisible until something is tried - so listing the pages IS the test: it comes back with
pages, or it fails, and either way the founder learns before a post is queued rather than
after one silently went nowhere.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

PROVIDER = "linkedin"

#: Composio's tool for "organizations where the authenticated user has a role (ACLs)".
#: The name says company INFO; what it actually returns is the ACL list, which is the
#: only way to discover pages rather than ask someone to paste a number.
LIST_PAGES_ACTION = "LINKEDIN_GET_COMPANY_INFO"

#: The role LinkedIn requires to post as the organization. Others (ANALYST, RECRUITER)
#: can see the page and cannot publish from it, so offering those would produce a choice
#: that fails at publish time.
POSTING_ROLE = "ADMINISTRATOR"


def organization_urn(company_id: str) -> str | None:
    """The page this company posts from, or None for the founder's own profile.

    None is the normal, safe answer: absent an explicit choice a post goes out under the
    person who connected the account, which is what LinkedIn does by default and what the
    product did before pages existed.
    """
    from app.repositories.integration_repository import IntegrationRepository

    try:
        row = IntegrationRepository().get_by_company_and_provider(
            company_id, PROVIDER) or {}
    except Exception as e:
        log.warning(f"linkedin page lookup failed: {e}")
        return None
    urn = ((row.get("config") or {}).get("organization_urn") or "").strip()
    if not urn:
        return None
    return urn if urn.startswith("urn:") else f"urn:li:organization:{urn}"


#: Composio's tool for "who am I", used only to learn the connected person's own urn.
WHOAMI_ACTION = "LINKEDIN_GET_MY_INFO"


def person_urn(company_id: str, *, refresh: bool = False) -> str | None:
    """The connected person's own urn, fetched once and remembered.

    Needed because `author` is REQUIRED on LinkedIn's post tool. Leaving it off does not
    quietly fall back to the person, as it first appeared - the call is rejected outright,
    which is why nothing has ever published. So even a personal post has to name its
    author, and the only place that name exists is LinkedIn.

    Cached on the integration row: it cannot change without reconnecting, and fetching it
    per post would put a network call and a failure mode in front of every publish.
    """
    from app.repositories.integration_repository import IntegrationRepository

    repo = IntegrationRepository()
    if not refresh:
        row = repo.get_by_company_and_provider(company_id, PROVIDER) or {}
        cached = ((row.get("config") or {}).get("person_urn") or "").strip()
        if cached:
            return cached

    from app.services.analytics.ads_platform_service import _run_async
    from app.services.integrations.integration_action_service import IntegrationActionService

    try:
        res = _run_async(IntegrationActionService().execute(
            company_id, PROVIDER, WHOAMI_ACTION, {}))
    except Exception as e:
        log.warning(f"linkedin whoami failed: {e}")
        return None
    if not res.get("success"):
        log.warning(f"linkedin whoami refused: {str(res.get('error'))[:140]}")
        return None

    urn = _person_urn_from(res)
    if urn:
        try:
            repo.merge_config(company_id, PROVIDER, {"person_urn": urn})
        except Exception as e:
            log.warning(f"could not cache linkedin person urn: {e}")
    return urn


def _person_urn_from(result) -> str:
    """A person urn out of the profile response, built from an id when needed."""
    found = {"urn": "", "id": ""}

    def walk(node, depth=0):
        if depth > 6 or found["urn"]:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if isinstance(value, str) and value.startswith("urn:li:person:"):
                found["urn"] = value
                return
            if not found["id"] and key in ("id", "sub", "person_id") \
                    and isinstance(value, str) and value.strip():
                found["id"] = value.strip()
        for value in node.values():
            walk(value, depth + 1)

    walk(result.get("data") if isinstance(result.get("data"), (dict, list)) else result)
    if found["urn"]:
        return found["urn"]
    return f"urn:li:person:{found['id']}" if found["id"] else ""


def author_urn(company_id: str) -> str | None:
    """What goes in the post's `author` field: the chosen page, else the person.

    Never None in normal operation - LinkedIn requires this field, so returning None means
    we could not learn who we are, and the caller must refuse to publish rather than send
    a post with no author and read the rejection as a platform outage.
    """
    return organization_urn(company_id) or person_urn(company_id)


def list_pages(company_id: str) -> dict:
    """The pages this connection may post from. Never raises.

    Returns {ok, pages: [{urn, id, name}], error} - `ok` false with a readable error is a
    real answer here, because "we could not read your pages" and "you administer none"
    lead the founder to different places, and collapsing them into an empty list sends
    them to the wrong one.
    """
    from app.services.analytics.ads_platform_service import _run_async
    from app.services.integrations.integration_action_service import IntegrationActionService

    try:
        res = _run_async(IntegrationActionService().execute(
            company_id, PROVIDER, LIST_PAGES_ACTION,
            {"role": POSTING_ROLE, "count": 50}))
    except Exception as e:
        log.warning(f"linkedin page list failed: {e}")
        return {"ok": False, "pages": [], "error": str(e)[:200]}

    if not res.get("success"):
        err = str(res.get("error") or "LinkedIn refused the request")[:250]
        low = err.lower()
        # The hint only helps when the cause is actually permission. Added to every
        # failure it sends someone to reconnect and grant access they already granted -
        # and the first thing it did was tell an unconnected workspace that its missing
        # permission was the problem, which is a wrong answer stated confidently.
        connection_problem = ("not connected" in low or "no connection" in low
                              or "connect" in low and "reconnect" not in low)
        permission_named = "scope" in low or "permission" in low or "403" in low
        hint = ("" if connection_problem or permission_named else
                " (this usually means the connection has no organization posting "
                "permission - reconnect and grant it)")
        return {"ok": False, "pages": [], "error": err + hint,
                "not_connected": connection_problem}
    return {"ok": True, "pages": _pages_from(res), "error": None}


def _pages_from(result: dict) -> list[dict]:
    """Pull {urn, id, name} out of whatever shape the ACL response arrived in.

    Walked rather than indexed. The response nests the organization under a role
    assignment, the field names differ between LinkedIn's versioned APIs, and a shape
    that does not match should yield no pages - never a crash, and never a page invented
    from a partial match.
    """
    seen: dict[str, dict] = {}
    _NAME_KEYS = ("localizedName", "name", "vanityName", "organizationName")

    def name_within(node, depth=0) -> str:
        """A display name from this node or anything nested in it.

        Needed because LinkedIn does not put the name beside the urn: the ACL entry holds
        `organization: urn:li:organization:111` and the name arrives in a SIBLING key,
        `organization~`, as a projection. Looking only in the dict that holds the urn
        returned every page unnamed - and a founder choosing between 111 and 222 with no
        names is exactly the wrong-page mistake this whole flow exists to prevent.
        """
        if depth > 4 or not isinstance(node, dict):
            return ""
        for key in _NAME_KEYS:
            val = node.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()[:120]
        # `localized` maps a locale to the name: {"en_US": "Zavorik AI"}.
        loc = node.get("localized")
        if isinstance(loc, dict):
            for val in loc.values():
                if isinstance(val, str) and val.strip():
                    return val.strip()[:120]
        for val in node.values():
            if isinstance(val, dict):
                found = name_within(val, depth + 1)
                if found:
                    return found
        return ""

    def is_organization(node: dict) -> bool:
        """An organization object, as opposed to any other dict with an `id`.

        Anchored on the fields only a page has - `organizationType`, `vanityName` - and
        not on `id` alone. Every nested object in this response has an id, and treating
        those as pages would offer the founder a list of timestamps to post from.
        """
        if not isinstance(node.get("id"), (int, str)):
            return False
        return any(key in node for key in
                   ("organizationType", "primaryOrganizationType", "vanityName"))

    def walk(node, depth=0):
        if depth > 6 or len(seen) >= 50:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        urns = [v for v in node.values()
                if isinstance(v, str) and v.startswith("urn:li:organization:")]
        # The live response carries no organization urn at all - the id arrives as a bare
        # integer (`"id": 144803486`) and the only urns in it belong to the PEOPLE who
        # created and last edited the page. Reading urn strings alone therefore found
        # nothing and reported "no pages" to someone who administers one. The urn is
        # built from the id instead, which is exactly what LinkedIn's own format is.
        if not urns and is_organization(node):
            built = f"urn:li:organization:{node['id']}"
            seen.setdefault(built, {"urn": built, "id": str(node["id"]),
                                    "name": name_within(node)})
            return
        for urn in urns:
            seen.setdefault(urn, {"urn": urn, "id": urn.rsplit(":", 1)[-1], "name": ""})
        # One urn in this entry: any name anywhere under it belongs to that page. Two or
        # more and the association is a guess, so the names are left off rather than
        # attached to whichever came first.
        if len(urns) == 1 and not seen[urns[0]]["name"]:
            seen[urns[0]]["name"] = name_within(node)
        for value in node.values():
            walk(value, depth + 1)

    walk(result.get("data") if isinstance(result.get("data"), (dict, list)) else result)
    return list(seen.values())


def choose_page(company_id: str, urn: str | None) -> dict:
    """Record which page to post from, or clear it to go back to the personal profile.

    The urn is stored as given after a shape check, and is NOT verified against the list
    here: the caller has just shown the founder that list, and re-fetching would fail the
    save whenever LinkedIn was briefly unreachable. The shape check is what stops a typo
    or a page NAME being written into a field the publisher will later trust.
    """
    from app.repositories.integration_repository import IntegrationRepository

    value = (urn or "").strip()
    if value and not value.startswith("urn:li:organization:"):
        if value.isdigit():
            value = f"urn:li:organization:{value}"
        else:
            return {"ok": False,
                    "error": "not a LinkedIn organization id - expected "
                             "urn:li:organization:<id> or the numeric id"}
    repo = IntegrationRepository()
    try:
        if not repo.get_by_company_and_provider(company_id, PROVIDER):
            return {"ok": False, "error": "LinkedIn is not connected"}
        # merge_config rather than a whole-config write: the row also carries the action
        # permissions and the connection details, and replacing the object to set one key
        # is how those get dropped by a later, unrelated change.
        repo.merge_config(company_id, PROVIDER, {"organization_urn": value or None})
    except Exception as e:
        log.warning(f"could not save linkedin page choice: {e}")
        return {"ok": False, "error": str(e)[:200]}
    log.info(f"linkedin author for {company_id[:8]}: "
             f"{value or 'the personal profile'}")
    return {"ok": True, "organization_urn": value or None}
