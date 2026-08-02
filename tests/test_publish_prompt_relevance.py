"""A "connect X to publish it" offer has to be about something publishable.

Asked to optimise an existing page for a keyword, the founder got an on-page checklist and
a content brief - two spreadsheets - under a banner reading "Connect WordPress if you want
it published automatically - the draft is ready either way". There was no draft, a checklist
is not a post, and the setup it asked for was for a step nobody had reached.
"""

from app.agents.ceo_agent import _has_publishable_draft


def test_a_checklist_and_a_brief_are_not_a_draft():
    """What the on-page optimisation run actually returned."""
    assert not _has_publishable_draft([
        {"format": "xlsx", "name": "on-page-seo-custom-website-development-company.xlsx"},
        {"format": "xlsx", "name": "content-brief-custom-website-development-company.xlsx"},
    ])


def test_a_rendered_report_is_something_you_act_on_not_something_you_post():
    assert not _has_publishable_draft([
        {"format": "html", "name": "seo-deep-dive-nucleoanalytics-com.html"}])
    assert not _has_publishable_draft([{"format": "csv", "name": "findings.csv"}])
    assert not _has_publishable_draft([])


def test_prose_is_publishable_however_it_is_packaged():
    """The writer's draft is markdown; the offer belongs there and only there."""
    assert _has_publishable_draft([{"format": "markdown", "name": "content.md"}])
    assert _has_publishable_draft([{"format": "docx", "name": "post.docx"}])
    # A draft shipped alongside its exports still counts.
    assert _has_publishable_draft([
        {"format": "markdown", "name": "content.md"},
        {"format": "xlsx", "name": "outline.xlsx"},
    ])


def test_the_gate_survives_a_missing_or_odd_format():
    assert not _has_publishable_draft([{"name": "mystery"}])
    assert not _has_publishable_draft([{"format": None}])
    assert _has_publishable_draft([{"format": "MARKDOWN"}])
