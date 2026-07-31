"""A content brief describes the business, not what its name sounds like."""

from app.agents.marketing.seo_specialist import SeoSpecialist


class _Brief(SeoSpecialist):
    """Everything the tool touches except the two calls that reach the network."""

    def __init__(self, page_text=""):
        self._page_text, self.seen_evidence = page_text, ""

    _fetch_page_text = staticmethod(lambda url, cap=6000: _Brief.page)   # replaced per-test
    def _search_web(self, q, **k): return "WEB RESULTS"
    def _publish_table(self, *a, **k): pass
    def _auto_save(self, *a, **k): pass
    def _opt(self, *a, **k): return ""
    def _site_for(self, args, *keys): return ""

    def _llm_json_ctx(self, prompt, *, evidence="", **k):
        self.seen_evidence = evidence
        return {"brief": {"target_keyword": "x", "outline": [
            {"heading": "H", "level": "H2", "notes": "n"}]}}


def _run(page_text, args):
    agent = _Brief()
    agent._fetch_page_text = lambda url, cap=6000: page_text
    out, _ = agent._content_brief_seo(args)
    return agent, out


def test_the_site_copy_is_put_in_front_of_the_model():
    """Given only "Nucleo Analytics" the brief invented a data-analytics firm - dashboards,
    data visualisation, "Empowering Data-Driven Enterprises". The real business is a
    digital marketing agency and its homepage says so."""
    agent, _ = _run("We do SEO, Google Ads and web development.",
                    {"target_keyword": "Nucleo Analytics", "url": "https://example.com"})

    assert "We do SEO, Google Ads and web development." in agent.seen_evidence
    assert "never from what the brand name sounds like" in agent.seen_evidence
    assert "WEB RESULTS" in agent.seen_evidence          # search evidence still included


def test_no_url_means_no_invented_business_context():
    """With nothing to read, the brief must not be handed a description of a business
    nobody looked at."""
    agent, _ = _run("", {"target_keyword": "content marketing"})
    assert "WHAT THIS BUSINESS ACTUALLY DOES" not in agent.seen_evidence


def test_an_unreachable_page_does_not_block_the_brief():
    agent, out = _run("", {"target_keyword": "x", "url": "https://down.example"})
    assert out["success"] is True
    assert "WHAT THIS BUSINESS ACTUALLY DOES" not in agent.seen_evidence
