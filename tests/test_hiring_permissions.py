"""Every hiring endpoint is gated, and gated on the right thing.

The failure this file exists to prevent is not a bug in a permission check - it is a route
added next year with the old copy-pasted dependency on it, quietly readable by anyone in
the workspace. So the first test walks the real router and asserts a slug on every
authenticated route, and the rest pin the consequences the slugs were split by:

  * reading candidate personal data is not the same as moving the pipeline;
  * moving the pipeline is not the same as creating an employee or spending money;
  * filing interview feedback must not carry the power to make an offer;
  * and destroying someone's data irreversibly stands alone.

The public routes are asserted to have NO auth, because the careers page and the
interview-slot link are meant to work for people with no account at all. That list is
short and closed on purpose: anything new appearing in it is a leak.
"""

import pytest

import app.api.v1.hiring_controller as hc
from app.core.exceptions import ForbiddenException
from app.core.dependencies import require_permission
from app.services.company.rbac_service import RbacService

#: The only endpoints a stranger may reach. Adding to this list is a security decision.
PUBLIC = {
    "GET /hiring/public/{company_ref}/jobs",
    "GET /hiring/public/{company_ref}/jobs/{slug}",
    "GET /hiring/public/{company_ref}/jobs/{slug}/ai-notice",
    "POST /hiring/public/{company_ref}/jobs/{slug}/apply",
    "GET /hiring/public/interview/{token}",
    "POST /hiring/public/interview/{token}/choose",
    # The job feed. Unauthenticated by necessity rather than by choice: Indeed and
    # Google cannot log in, and a feed nobody can fetch distributes nothing.
    "GET /hiring/public/{company_ref}/feed.xml",
    "GET /hiring/public/{company_ref}/feed.json",
}

HIRING_SLUGS = {
    "hiring.view", "hiring.interview", "hiring.manage",
    "hiring.publish", "hiring.deploy", "hiring.audit", "hiring.data.erase",
}


def _slug_of(dependency) -> str | None:
    """The permission a route's dependency closes over, if any."""
    fn = getattr(dependency, "call", None)
    if fn is None or not getattr(fn, "__closure__", None):
        return None
    for cell in fn.__closure__:
        value = cell.cell_contents
        if isinstance(value, str) and value.startswith("hiring."):
            return value
    return None


def _routes() -> dict:
    out = {}
    for route in hc.router.routes:
        slug = None
        for dep in route.dependant.dependencies:
            slug = slug or _slug_of(dep)
        out[f"{sorted(route.methods)[0]} {route.path}"] = slug
    return out


# ── Nothing is left open ─────────────────────────────────────────────────────

def test_every_authenticated_route_carries_a_permission():
    ungated = [name for name, slug in _routes().items()
               if slug is None and name not in PUBLIC]
    assert ungated == [], f"routes reachable by any workspace member: {ungated}"


def test_only_the_known_public_routes_are_unauthenticated():
    """A new route without a permission is a leak; a new route in PUBLIC is a decision
    somebody has to make deliberately by editing this list."""
    actually_open = {name for name, slug in _routes().items() if slug is None}
    assert actually_open == PUBLIC


def test_no_route_invents_a_slug_that_the_migration_never_created():
    used = {slug for slug in _routes().values() if slug}
    assert used <= HIRING_SLUGS, f"slug with no grant behind it: {used - HIRING_SLUGS}"


# ── The slugs mean what they say ─────────────────────────────────────────────

@pytest.mark.parametrize("route,expected", [
    # Reading people's details is its own permission, not a side effect of membership.
    ("GET /hiring/requisitions", "hiring.view"),
    ("GET /hiring/candidates/{candidate_id}/resume", "hiring.view"),
    ("GET /hiring/talent", "hiring.view"),
    # Moving the pipeline.
    ("POST /hiring/requisitions", "hiring.manage"),
    ("POST /hiring/candidates/{candidate_id}/screen", "hiring.manage"),
    ("POST /hiring/candidates/{candidate_id}/offer", "hiring.manage"),
    # Changes the company's public website.
    ("POST /hiring/requisitions/{requisition_id}/publish", "hiring.publish"),
    ("DELETE /hiring/requisitions/{requisition_id}/publish", "hiring.publish"),
    # Creates an employee, or starts paying a vendor.
    ("POST /hiring/candidates/{candidate_id}/deploy", "hiring.deploy"),
    ("POST /hiring/candidates/{candidate_id}/onboard", "hiring.deploy"),
    ("DELETE /hiring/external-agents/{employee_id}", "hiring.deploy"),
    # Demographic breakdowns of who the screen selects.
    ("GET /hiring/bias-audit", "hiring.audit"),
    # Irreversible destruction of personal data.
    ("POST /hiring/candidates/{candidate_id}/erase", "hiring.data.erase"),
    ("POST /hiring/retention/sweep", "hiring.data.erase"),
])
def test_route_is_gated_on_its_consequence(route, expected):
    assert _routes()[route] == expected


def test_filing_feedback_does_not_carry_the_power_to_make_an_offer():
    """An interviewer is added for one panel. They must be able to file an assessment
    and must not be able to act on it."""
    routes = _routes()
    assert routes["POST /hiring/candidates/{candidate_id}/feedback"] == "hiring.interview"
    assert routes["POST /hiring/candidates/{candidate_id}/offer"] == "hiring.manage"


def test_reading_the_board_does_not_carry_the_power_to_erase_it():
    routes = _routes()
    assert routes["GET /hiring/requisitions"] != routes["POST /hiring/retention/sweep"]


# ── The check itself ─────────────────────────────────────────────────────────

def _ctx(role="member", permissions=()):
    return {"role": role, "permissions": list(permissions),
            "is_full_access": role in ("owner", "admin")}


def test_a_member_without_the_slug_is_refused():
    with pytest.raises(ForbiddenException):
        require_permission(_ctx(permissions=["hiring.view"]), "hiring.data.erase")


def test_a_member_with_the_slug_passes():
    require_permission(_ctx(permissions=["hiring.data.erase"]), "hiring.data.erase")


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_owner_and_admin_pass_everything_without_an_explicit_grant(role):
    """They hold the workspace; a permission list they can edit is not a boundary for
    them. Stated here so the absence of grants is read as intent, not oversight."""
    for slug in sorted(HIRING_SLUGS):
        assert RbacService().has_permission(_ctx(role=role), slug) is True


def test_a_user_with_no_membership_holds_nothing():
    empty = {"role": None, "permissions": [], "is_full_access": False}
    for slug in sorted(HIRING_SLUGS):
        assert RbacService().has_permission(empty, slug) is False
