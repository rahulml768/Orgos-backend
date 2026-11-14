"""A post that makes a claim the company's sources do not support is rewritten once, before the founder
sees it; what is still unsupported afterwards is reported as before."""
from app.agents.marketing.social_copy import SocialCopyMixin


class Writer(SocialCopyMixin):
    def __init__(self, rewrite):
        self.rewrite, self.asked = rewrite, 0

    def claim_sources(self):
        return "SOURCES: Delivery is available on Sunday."

    def unsourced_claims(self, text):
        return ['"guaranteed Sunday delivery" - never promised'] if "guaranteed" in text else []

    def _llm_json_ctx(self, instruction, evidence="", **kw):
        self.asked += 1
        if isinstance(self.rewrite, Exception):
            raise self.rewrite
        return self.rewrite


POST = {"platform": "twitter", "copy": "Free shipping and guaranteed Sunday delivery. Shop now.", "hashtags": ""}


def test_a_flagged_claim_is_rewritten_out_and_the_post_is_checked_again():
    w = Writer({"posts": [{"platform": "twitter", "copy": "Free shipping, and Sunday delivery is available.", "hashtags": ""}]})
    posts = [dict(POST)]
    assert w.ensure_sourced(posts, "t") == []
    assert posts[0]["copy"].startswith("Free shipping, and Sunday delivery is available")
    assert "unsourced" not in posts[0] and w.asked == 1


def test_a_rewrite_that_keeps_the_claim_is_still_reported():
    w = Writer({"posts": [{"platform": "twitter", "copy": "Guaranteed? guaranteed Sunday delivery!", "hashtags": ""}]})
    posts = [dict(POST)]
    left = w.ensure_sourced(posts, "t")
    assert left and left[0]["claims"]


def test_if_the_rewrite_cannot_run_the_post_is_reported_not_hidden():
    w = Writer(RuntimeError("model down"))
    posts = [dict(POST)]
    left = w.ensure_sourced(posts, "t")
    assert left and posts[0]["unsourced"] and posts[0]["copy"] == POST["copy"]


def test_a_clean_post_costs_no_model_call():
    w = Writer({"posts": []})
    assert w.ensure_sourced([{"platform": "twitter", "copy": "Free shipping on all orders, today only here."}], "t") == []
    assert w.asked == 0
