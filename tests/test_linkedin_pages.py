"""Whose name goes on a LinkedIn post.

The costly mistake here is not an error, it is a post that succeeds under the wrong
identity: it appears in real followers' feeds, and deleting it does not unsee it. So what
is tested is mostly refusals - the page name that is not an id, the ambiguous entry whose
name is left off rather than guessed, and the default that keeps a workspace which never
chose a page behaving exactly as it did before pages existed.
"""

from app.services.social.linkedin_pages import _pages_from


def acl(*entries) -> dict:
    return {"data": {"elements": list(entries)}}


def entry(urn, name=None, role="ADMINISTRATOR"):
    out = {"role": role, "organization": urn}
    if name is not None:
        out["organization~"] = {"localizedName": name}
    return out


# ── reading the pages out of LinkedIn's shape ────────────────────────────────

def test_the_name_is_found_in_the_sibling_projection():
    """LinkedIn puts the urn in `organization` and the name in `organization~`, not
    together. Reading only the dict holding the urn returned every page unnamed."""
    pages = _pages_from(acl(entry("urn:li:organization:111", "Zavorik AI"),
                            entry("urn:li:organization:222", "Old Brand")))
    by_urn = {p["urn"]: p["name"] for p in pages}
    assert by_urn["urn:li:organization:111"] == "Zavorik AI"
    assert by_urn["urn:li:organization:222"] == "Old Brand"


def test_a_locale_map_is_read_as_a_name():
    pages = _pages_from({"elements": [{
        "organization": "urn:li:organization:333",
        "organization~": {"name": {"localized": {"en_US": "Nucleo"}}},
    }]})
    assert pages[0]["name"] == "Nucleo"


def test_the_numeric_id_travels_with_the_urn():
    """The publisher needs the urn; a person picking from a list needs the id to match
    it against the page URL they know."""
    pages = _pages_from(acl(entry("urn:li:organization:987654321", "Zavorik AI")))
    assert pages[0]["id"] == "987654321"


def test_a_page_with_no_name_is_still_offered():
    """Unnamed is worse to choose from, and dropping it would hide a page the founder
    actually administers."""
    pages = _pages_from(acl(entry("urn:li:organization:555")))
    assert [p["urn"] for p in pages] == ["urn:li:organization:555"]
    assert pages[0]["name"] == ""


def test_an_unrecognised_shape_yields_no_pages_rather_than_raising():
    assert _pages_from({"nothing": "here"}) == []
    assert _pages_from({"data": {"elements": []}}) == []


def test_two_urns_in_one_entry_leave_the_name_off():
    """With two ids beside one name, attaching it to either is a guess - and a guess
    here labels a page with another page's name, which is how the wrong one gets picked."""
    pages = _pages_from({"elements": [{
        "organization": "urn:li:organization:111",
        "parentOrganization": "urn:li:organization:999",
        "organization~": {"localizedName": "Zavorik AI"},
    }]})
    assert {p["urn"] for p in pages} == {"urn:li:organization:111",
                                         "urn:li:organization:999"}
    assert all(p["name"] == "" for p in pages)


# ── the choice, and what is refused ──────────────────────────────────────────

def test_a_page_name_is_refused_as_an_id(monkeypatch):
    """Typing the page's name where its id belongs must fail loudly. Stored, it would be
    written into the author field and every post would fail at publish time instead."""
    from app.services.social import linkedin_pages

    out = linkedin_pages.choose_page("co-1", "Zavorik AI")
    assert out["ok"] is False
    assert "organization id" in out["error"]


def test_a_bare_numeric_id_is_accepted_and_normalised(monkeypatch):
    """A founder reading the id off their page URL should not have to know the urn form."""
    from app.services.social import linkedin_pages

    saved = {}

    class _Repo:
        def get_by_company_and_provider(self, *_a, **_k):
            return {"id": "row-1", "config": {}}

        def merge_config(self, company_id, provider, patch, **_k):
            saved.update(patch)
            return {}

    monkeypatch.setattr("app.repositories.integration_repository.IntegrationRepository",
                        _Repo)
    out = linkedin_pages.choose_page("co-1", "987654321")
    assert out["ok"] is True
    assert saved["organization_urn"] == "urn:li:organization:987654321"


def test_clearing_the_choice_goes_back_to_the_person(monkeypatch):
    from app.services.social import linkedin_pages

    saved = {}

    class _Repo:
        def get_by_company_and_provider(self, *_a, **_k):
            return {"id": "row-1", "config": {"organization_urn": "urn:li:organization:1"}}

        def merge_config(self, company_id, provider, patch, **_k):
            saved.update(patch)
            return {}

    monkeypatch.setattr("app.repositories.integration_repository.IntegrationRepository",
                        _Repo)
    out = linkedin_pages.choose_page("co-1", "")
    assert out["ok"] is True
    assert saved["organization_urn"] is None


# ── the default ──────────────────────────────────────────────────────────────

def test_no_page_chosen_means_no_author_field(monkeypatch):
    """Returning None rather than the person's own urn is what keeps the personal path
    byte-for-byte what it already was: the publisher only sets `author` when there is a
    page, so a workspace that never picks one cannot be changed by this feature."""
    from app.services.social import linkedin_pages

    class _Repo:
        def get_by_company_and_provider(self, *_a, **_k):
            return {"id": "row-1", "config": {}}

    monkeypatch.setattr("app.repositories.integration_repository.IntegrationRepository",
                        _Repo)
    assert linkedin_pages.author_urn("co-1") is None


# ── the identity every platform requires ─────────────────────────────────────

def test_all_three_publish_tools_have_an_identity_field_mapped():
    """Read from the live schemas, not assumed: LinkedIn requires author, Facebook
    page_id, Instagram ig_user_id. Copy without the identity is rejected outright, which
    is why nothing had ever published and why it read as a platform outage."""
    from app.services.workflow.approval_service import ApprovalService

    assert ApprovalService._POST_IDENTITY_FIELD == {
        "linkedin": "author",
        "facebook": "page_id",
        "instagram": "ig_user_id",
    }


def test_the_post_carries_the_field_composio_actually_declares():
    """`text` was passed where the tool declares `commentary`, and unmapped keys pass
    through unchanged - so the copy arrived under a name nothing reads."""
    from app.services.workflow.approval_service import ApprovalService

    _, props_fn = ApprovalService._PERSONAL_POST_ACTIONS["linkedin"]
    props = props_fn("hello world")
    assert props["commentary"] == "hello world"
    assert "text" not in props


def test_every_publish_slug_reaches_a_composio_tool():
    """An unmapped slug is not a degraded publish, it is "tool not found" at the moment
    somebody presses approve."""
    from app.integrations.actions import NO_COMPOSIO_EQUIVALENT, PIPEDREAM_TO_COMPOSIO
    from app.services.workflow.approval_service import ApprovalService

    for platform, (slug, _fn) in ApprovalService._PERSONAL_POST_ACTIONS.items():
        assert slug not in NO_COMPOSIO_EQUIVALENT, platform
        assert PIPEDREAM_TO_COMPOSIO.get(slug), f"{platform}: {slug} is unmapped"


def test_the_post_overrides_the_workspace_default(monkeypatch):
    """Two pages on one connection is two authors, not two connections - so the post
    decides and the stored choice is only what it falls back to."""
    from app.services.workflow.approval_service import ApprovalService

    svc = ApprovalService.__new__(ApprovalService)
    got = svc._post_identity("co-1", "linkedin",
                             {"organization_urn": "urn:li:organization:777"})
    assert got == "urn:li:organization:777"


def test_a_page_urn_wins_over_the_person(monkeypatch):
    from app.services.social import linkedin_pages

    monkeypatch.setattr(linkedin_pages, "organization_urn",
                        lambda _c: "urn:li:organization:5")
    monkeypatch.setattr(linkedin_pages, "person_urn",
                        lambda *_a, **_k: "urn:li:person:me")
    assert linkedin_pages.author_urn("co-1") == "urn:li:organization:5"


def test_a_person_urn_is_built_from_a_bare_id():
    """The profile response carries an id, not always a urn - and `author` only accepts
    the urn form."""
    from app.services.social.linkedin_pages import _person_urn_from

    assert _person_urn_from({"data": {"sub": "AbC123"}}) == "urn:li:person:AbC123"
    assert _person_urn_from(
        {"data": {"id": "x", "owner": "urn:li:person:REAL"}}) == "urn:li:person:REAL"
    assert _person_urn_from({"data": {}}) == ""


# ── the shape LinkedIn actually returns ──────────────────────────────────────

def test_the_live_shape_carries_a_bare_id_and_no_organization_urn():
    """Verified against the real response, which is why the first version found nothing.

    LinkedIn returns the org as `"id": 144803486` with no organization urn anywhere - and
    the only urns present belong to the PEOPLE who created and last edited the page. A
    parser reading urn strings reported "no pages" to someone who administers one.
    """
    live = {"data": {
        "id": 144803486,
        "localizedName": "Agentra",
        "vanityName": "agentra69",
        "organizationType": "PUBLIC_COMPANY",
        "localizedWebsite": "https://www.agentra.live/",
        "created": {"actor": "urn:li:person:4uIBjJaglA", "time": 1788321133453},
        "lastModified": {"actor": "urn:li:person:L2yP-2VL-x", "time": 1788321164567},
    }}
    assert _pages_from(live) == [{
        "urn": "urn:li:organization:144803486",
        "id": "144803486",
        "name": "Agentra",
    }]


def test_a_person_urn_in_the_page_is_never_read_as_the_page():
    """`created.actor` is whoever made the page - a colleague, usually. Posting as them
    is not a degraded result, it is posting as the wrong human."""
    live = {"data": {"id": 1, "vanityName": "x", "localizedName": "X",
                     "created": {"actor": "urn:li:person:SOMEONE_ELSE"}}}
    urns = {p["urn"] for p in _pages_from(live)}
    assert urns == {"urn:li:organization:1"}


def test_a_nested_object_with_an_id_is_not_offered_as_a_page():
    """Every sub-object in the response has an id. Anchoring on id alone would offer a
    list of timestamps to post from."""
    live = {"data": {"id": 7, "vanityName": "real", "localizedName": "Real",
                     "created": {"id": 999, "time": 123},
                     "defaultLocale": {"id": 888, "country": "US"}}}
    assert {p["id"] for p in _pages_from(live)} == {"7"}
