"""News and introductions are built on what sets the company apart, and never name a rival.

The competitor analysis reached the writer as one of five long documents, and whether a post
stood on the difference was chance. The section is now handed to the writer and the designer
as the spine, and any sentence or image that names a competitor is taken out or sent back.
"""
from app.agents.marketing.social_media_manager import (SocialMediaManager, _INTRO_BRIEF,
                                                       _NEWS_BRIEF)
import app.services.departments.marketing_foundation as mf

_ANALYSIS = """# Competitor Analysis

## At a glance
| Competitor | What they lead with |
| :--- | :--- |
| **Rival One** (`rivalone.example`) | AI helpers |
| Second Co (second.example) | Work OS |

## Rival One (rivalone.example)
They lead with helpers.

## How we stand apart
- Nothing goes out until the founder approves it, in one tap.
- One team with a lead per department, not a pile of tools.

## Where we are exposed
- Few reviews yet.
"""


def test_the_difference_and_the_rivals_are_read_from_the_analysis(monkeypatch):
    class Repo:
        def list(self, cid):
            return [{"document_key": "competitor_analysis", "content": _ANALYSIS}]
    monkeypatch.setattr("app.repositories.marketing_foundation_repository."
                        "MarketingFoundationRepository", Repo)
    apart, rivals = mf.stand_apart("co-1")
    assert apart.startswith("## How we stand apart") and "one tap" in apart
    assert "Few reviews" not in apart
    assert {"Rival One", "rivalone.example", "Second Co", "second.example"} <= set(rivals)


def test_no_analysis_is_no_spine():
    assert mf.stand_apart("") == ("", [])


def test_a_sentence_that_names_a_rival_is_taken_out():
    posts = [{"copy": "Unlike Rival One, we wait for you. Nothing goes out until you approve it.\n\n"
                      "See ourco.example"}]
    out = SocialMediaManager._without_rivals(posts, ["Rival One", "rivalone.example"])
    assert "Rival One" not in out[0]["copy"]
    assert "Nothing goes out until you approve it." in out[0]["copy"]


def test_a_post_without_rivals_is_left_alone():
    posts = [{"copy": "One team, a lead per department."}]
    assert SocialMediaManager._without_rivals(posts, ["Rival One"])[0]["copy"] == \
        "One team, a lead per department."


def test_both_briefs_stand_on_the_difference_and_name_no_one():
    for brief in (_INTRO_BRIEF, _NEWS_BRIEF):
        assert "SETS US APART" in brief
        assert "competitor" in brief and ("never name" in brief.lower()
                                          or "never by naming" in brief.lower())
