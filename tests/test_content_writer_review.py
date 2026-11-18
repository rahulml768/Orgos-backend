"""Content writer review fixes, one block per finding. Offline: every model, fetch,
repository and approval call is stubbed."""

import time
from types import SimpleNamespace

import pytest

import app.agents.marketing.writer_research as research
from app.agents.auto_brief import compile_brief
from app.agents.job_file import JobFile
from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.marketing.content_writer import ContentWriter


def writer(request: str = "", job=None) -> ContentWriter:
    w = object.__new__(ContentWriter)
    w.company_id = "co-test"
    w.node = {"name": "Blake", "role": "content_writer", "department_id": None}
    w._task = request
    w._job = job if job is not None else SimpleNamespace(request=request)
    w._auto_save = lambda *a, **k: None
    w._publish_table = lambda *a, **k: None
    w._keep = lambda manifest: manifest
    return w


def refuse(*a, **k):
    raise AssertionError("must not be called")


# 1 · A request naming the tool's own format stays with that tool.

@pytest.mark.parametrize("tool,request_text", [
    ("write_case_study", "Write this case study in one paragraph."),
    ("write_email_sequence", "Write this email as one paragraph."),
    ("write_ad_copy", "Give me the ad copy as a single paragraph."),
    ("repurpose_content", "Repurpose the article into an email of one paragraph."),
])
def test_one_paragraph_in_a_named_format_keeps_its_writer(monkeypatch, tool, request_text):
    w = writer(request_text)
    monkeypatch.setattr(w, "_write_blog_post", refuse)
    monkeypatch.setattr(w, "_write_paragraph", refuse)
    method = {"write_case_study": "_write_case_study", "write_email_sequence":
              "_write_email_sequence", "write_ad_copy": "_write_ad_copy",
              "repurpose_content": "_repurpose_content"}[tool]
    monkeypatch.setattr(w, method, lambda args: ({"success": False}, {"type": tool}))
    _, action = w._execute_extra(tool, {"source_content": "x", "target_formats": ["email"]})
    assert action["type"] == tool


def test_an_unnamed_format_revision_still_goes_to_the_paragraph_editor(monkeypatch):
    w = writer("Shorten that introduction to one paragraph of 60 words.")
    monkeypatch.setattr(w, "_write_blog_post", lambda args: (
        {"success": False}, {"type": "write_blog_post"}))
    _, action = w._execute_extra("write_case_study", {})
    assert action["type"] == "write_blog_post"


# 2 · A case study is returned whether or not the quality gate ran.

def test_case_study_content_is_returned_when_the_gate_does_not_run(monkeypatch):
    w = writer("Case study for Acme")
    stored = []
    w._files = SimpleNamespace(write_doc=lambda *a, **k: stored.append(k) or {})
    monkeypatch.setattr(w, "_llm_json_ctx", lambda *a, **k: {
        "headline": "Acme ships faster",
        "sections": [{"section": "challenge", "heading": "The challenge",
                      "content": "Orders took a week to leave the warehouse."}]})
    monkeypatch.setattr(w, "_check_and_publish", lambda *a, **k: None)
    monkeypatch.setattr(w, "_target_words", lambda *a: None)
    result, _ = w._write_case_study({"client_name": "Acme", "problem": "Slow orders",
                                     "solution": "Reworked picking"})
    assert result["success"] is True
    assert "Orders took a week" in result["content"]
    assert result["content"].startswith("# Acme ships faster")
    assert result["quality"]["error"] == "quality_gate_not_run"
    assert stored and "Orders took a week" in stored[0]["markdown"]


# 3 · Quality reports belong to the run that made them.

def test_reports_travel_on_the_action_and_never_on_the_instance(monkeypatch):
    w = writer("Write posts")
    w._quality = SimpleNamespace(measure_final=lambda text: {"user_note": "n",
                                                            "ai_score_after": None})
    monkeypatch.setattr(w, "_write_social_posts", lambda args: (
        {"success": True, "posts": [{"copy": "A post."}]}, {"type": "write_social_posts"}))
    _, action = w._execute_extra("write_social_posts", {"topic": "t"})
    assert action["content_quality"][0]["user_note"] == "n"
    assert "_content_quality_reports" not in vars(w)

    monkeypatch.setattr(ContentBaseAgent, "_result", lambda self, o, a, d: {"output": o})
    assert "content_quality" in w._result("reply", [action], [])
    assert "content_quality" not in w._result("next turn", [{"type": "x"}], [])


# 4 · Client subpages: same host by parsed hostname, relative links resolved.

def test_client_subpages_are_same_origin_only(monkeypatch):
    w = writer("demolition services blog")
    read = []
    site = {"url": "https://www.client.com", "links": [
        {"url": "/about-us", "text": "About us"},
        {"url": "https://client.com/services/demolition", "text": "Demolition"},
        {"url": "https://evil.com/?source=client.com/demolition", "text": "Demolition"},
        {"url": "https://client.com.evil.com/demolition", "text": "Demolition"},
        {"url": "javascript:alert(1)", "text": "Demolition"},
    ]}

    def read_site(url):
        read.append(url)
        return {"success": True, "text_blocks": ["Page text."]}

    w._client_subpages(site, read_site)
    assert read == ["https://www.client.com/about-us", "https://client.com/services/demolition"]


# 5 · SERP study: structured URLs, bounded, never past its deadline.

def test_serp_reads_structured_urls_in_parallel_under_a_deadline(monkeypatch):
    import app.services.analytics.site_reader as sr
    w = writer()
    monkeypatch.setattr(w, "_search_results", lambda q, max_results=8, factual=False: [
        {"url": "https://a.com/1"}, {"url": "https://a.com/2"},     # same host twice
        {"url": "ftp://files.example/x"}, {"url": "https://slow.com/"},
        {"url": "https://b.com/"}])
    fetched = []
    page = "<html><body><h2>Do I need a permit?</h2><p>" + "word " * 50 + "</p></body></html>"

    def get_public(url, limit, timeout=None):
        fetched.append(url)
        if "slow" in url:
            time.sleep(3)
        return SimpleNamespace(status_code=200, text=page,
                               headers={"content-type": "text/html"})

    monkeypatch.setattr(sr, "get_public", get_public)
    monkeypatch.setattr(research, "_SERP_DEADLINE", 0.5)
    started = time.time()
    serp = w._serp_structure("demolition")
    assert time.time() - started < 2
    assert sorted(fetched) == ["https://a.com/1", "https://b.com/", "https://slow.com/"]
    assert serp["pages_measured"] == 2
    assert "Do I need a permit?" in serp["questions_they_answer"]


def test_private_addresses_are_not_public():
    from app.services.analytics.site_reader import is_public_http
    assert not is_public_http("http://127.0.0.1/admin")
    assert not is_public_http("http://169.254.169.254/latest/meta-data")
    assert not is_public_http("file:///etc/passwd")


# 6 · Research can be switched off in plain words, and it stays off on revisions.

@pytest.mark.parametrize("text", [
    "Write a blog post. Only use the information below: we repair chairs.",
    "Blog on chair repair - don't browse, use my data only.",
    "Use only these facts: we repair chairs.",
    "Blog likho, sirf ye info use karo: hum chairs repair karte hain.",
    "Research mat karo, bas ye points use karo.",
])
def test_no_research_is_recorded_in_the_brief(text):
    assert compile_brief(text)["fields"]["research"]["value"] == "not allowed"


def test_research_stays_allowed_by_default_and_off_across_a_revision():
    assert "research" not in compile_brief("Write a blog about chair repair.")["fields"]
    first = JobFile.open("Write a blog on chair repair. Use only the information below.")
    revision = JobFile.open("Isko short kar", prior=first.to_persist())
    assert revision.brief_value("research") == "not allowed"


def test_no_research_means_no_web_search(monkeypatch):
    w = writer("Use only the information below: we repair chairs.")
    monkeypatch.setattr(w, "_search_web", refuse)
    monkeypatch.setattr(w, "_search_results", refuse)
    monkeypatch.setattr(w, "_search_found", refuse)
    monkeypatch.setattr(w, "_serp_structure", refuse)
    monkeypatch.setattr(w, "_client_site_brief", refuse)
    assert not w._external_research_allowed({"external_research": False})
    evidence, serp, _ = w._blog_evidence("Chairs", "chair repair", w._task, "blog", False)
    assert evidence == w._task and serp == {}


def test_no_research_still_reads_the_client_site_the_founder_named(monkeypatch):
    """Research off keeps the web out, not the client: with it off, an NCA Excavating
    article never named NCA."""
    w = writer("Brand: NCA Excavating. Website - https://www.ncaexcavating.com/")
    monkeypatch.setattr(w, "_search_web", refuse)
    monkeypatch.setattr(w, "_search_results", refuse)
    monkeypatch.setattr(w, "_search_found", refuse)
    monkeypatch.setattr(w, "_serp_structure", refuse)
    monkeypatch.setattr(w, "_foreign_site_url", lambda: "https://www.ncaexcavating.com/")
    monkeypatch.setattr(w, "_client_site_brief", lambda topic="": "CLIENT - NCA Excavating")
    evidence, serp, _ = w._blog_evidence("Tear-downs", "demolition", w._task, "blog", False)
    assert evidence.startswith("CLIENT - NCA Excavating") and w._task in evidence
    assert serp == {}


# 7 · Publishing: a saved draft is never lost behind a generic error.

class Repo:
    created, fetched = [], []

    def create_draft(self, company_id, data):
        Repo.created.append(data)
        return {"id": "post-1", "slug": "chair-repair", "excerpt": None}

    def get_by_id(self, post_id, company_id):
        Repo.fetched.append(post_id)
        return {"id": post_id, "slug": "chair-repair", "title": "Chair repair",
                "body_markdown": "Body " * 60}


@pytest.fixture
def repo(monkeypatch):
    import app.repositories.blog_repository as br
    Repo.created, Repo.fetched = [], []
    monkeypatch.setattr(br, "BlogRepository", Repo)
    return Repo


def test_failed_approval_returns_the_saved_draft(monkeypatch, repo):
    import app.services.workflow.approval_service as aps

    class Down:
        def request_approval(self, **kw):
            raise RuntimeError("approvals table unavailable")

    monkeypatch.setattr(aps, "ApprovalService", Down)
    result, action = writer()._publish_blog_post(
        {"title": "Chair repair", "body_markdown": "Body " * 60})
    assert result["partial_success"] is True and result["draft_saved"] is True
    assert result["approval_created"] is False
    assert result["post_id"] == "post-1" and result["slug"] == "chair-repair"
    assert action["type"] == "blog_draft_saved"


def test_retry_with_post_id_asks_again_without_a_second_draft(monkeypatch, repo):
    import app.services.workflow.approval_service as aps

    class Up:
        def request_approval(self, **kw):
            return {"id": "ap-1", "title": kw["title"]}

    monkeypatch.setattr(aps, "ApprovalService", Up)
    result, _ = writer()._publish_blog_post(
        {"title": "Chair repair", "body_markdown": "", "post_id": "post-1"})
    assert result["success"] is True and result["approval_id"] == "ap-1"
    assert repo.created == [] and repo.fetched == ["post-1"]


# 8 · The split social writer keeps the language rules it had.

def test_social_language_rules_by_register():
    assert "Hinglish" in ContentWriter._social_language_rules("hinglish", "", "t")
    assert "Devanagari" in ContentWriter._social_language_rules("hi", "", "t")
    assert "in Tamil" in ContentWriter._social_language_rules("", "Tamil", "t")
