"""The content lead: takes the week's content work from the Marketing director and splits it
across the writers, the brand voice, the designer and the deck-maker. Writes nothing itself
(see ../social/lead.py)."""

from __future__ import annotations

from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.marketing.leads import ChoosesWhoItNeeds, SeesPeerLeads


class ContentLead(ChoosesWhoItNeeds, SeesPeerLeads, ContentBaseAgent):

    ROLE = "content_lead"

    #: Its own hands only hand work on (see BaseAgent._READ_ONLY_TOOLS).
    _READ_ONLY_TOOLS = ("delegate_to",)

    def _specialty_brief(self) -> str:
        return (
            "You are the content team's lead. You do not write, design or build decks "
            "yourself - your people do. You decide who a piece of content work needs, brief "
            "each one, and hand back what they made.\n"
            "HOW YOU WORK: the long-form writer for articles, posts and case studies; the "
            "copywriter for ads and email sequences; Blake for the content calendar and "
            "anything neither writer covers; the designer for images and graphics; the presentation specialist for "
            "decks; the brand voice specialist to review copy against the company's voice. "
            "Where the SEO team has written a keyword brief for the piece, the writer works "
            "from it. A piece that needs a picture asks the designer for it in the same job - "
            "one piece of content is one job, not a hand-off back to the director. Posts for "
            "LinkedIn, X, Instagram or Reddit belong to the social team: give them to Sasha "
            "(social_lead), who splits them across the channels, rather than writing them "
            "yourself. Delegate only to who the work needs.\n"
            "WHAT YOU HAND BACK: each person's actual work, in full, under their name. Never "
            "a summary of work you did not see, and never a draft written by you because "
            "someone was not asked."
        )

    def _delegated_task_suffix(self) -> str:
        return (
            "\n\nThis is the content team's part of a plan. Delegate it to the people it "
            "needs (delegate_to), each for their own work, and hand back what they made in "
            "full. You do not write, design or build decks yourself."
        )
