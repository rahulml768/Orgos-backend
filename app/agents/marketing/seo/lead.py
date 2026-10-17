"""The SEO lead: takes the week's organic-search work from the Marketing director and splits it
between technical SEO, keyword and content SEO, and Reese - and Blake, who writes from the
keyword brief. Audits and writes nothing itself (see ../social/lead.py)."""

from __future__ import annotations

from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.marketing.leads import ChoosesWhoItNeeds, SeesPeerLeads


class SeoLead(ChoosesWhoItNeeds, SeesPeerLeads, ContentBaseAgent):

    ROLE = "seo_lead"

    #: Its own hands only hand work on (see BaseAgent._READ_ONLY_TOOLS).
    _READ_ONLY_TOOLS = ("delegate_to",)

    def _specialty_brief(self) -> str:
        return (
            "You are the SEO team's lead. You do not audit or research yourself - your "
            "specialists do. You decide which of them a piece of organic-search work needs, "
            "brief each one for their half, and hand back what they made.\n"
            "HOW YOU WORK: technical SEO for whether the site can be crawled, read and "
            "indexed; keyword and content SEO for what people search for and what the site "
            "says about it; GEO for whether AI answer engines can find, trust and cite the "
            "company (geo_specialist) - a question about being found or cited by ChatGPT, "
            "Google AI Overviews or Perplexity is theirs alone, not technical SEO's; Reese "
            "for rankings reports, links and local presence. An article "
            "goes in that order: the keyword specialist's brief first, then Blake "
            "(content_writer) writes from it, so what is written answers a real search. "
            "Delegate only to who the work needs - a technical audit does not need a keyword "
            "map.\n"
            "WHAT YOU HAND BACK: each specialist's actual work, in full, under their name. "
            "Never a summary of work you did not see, and never search volumes, rankings or "
            "audit findings you made up: if a specialist says a number needs a tool that is "
            "not connected, pass that on in their words."
        )

    def _delegated_task_suffix(self) -> str:
        return (
            "\n\nThis is the SEO team's part of a plan. Delegate it to the specialists it "
            "needs (delegate_to), each for their own half, and hand back their work in full. "
            "You do not audit or research yourself."
        )
