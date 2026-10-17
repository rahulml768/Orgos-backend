"""The social lead: takes the week's social work from the Marketing director and splits it
across the channel specialists.

Taylor plans the department a person at a time, and "social" was five people's worth of
work in one remit. The lead is the one she hands it to: one item, "the social work for
this", which the lead turns into a LinkedIn piece for Lena, an X thread for Theo, a
caption for Ivy, a Reddit answer for Riley - each for their own channel, from one source
rather than five unrelated rewrites. The lead writes nothing itself.

It is a coordinator in the ordinary sense (an agent with reports delegates to them - see
BaseAgent._delegate), so everything below the lead keeps the rules it already has: the
channel specialists are Quinn's machinery, Reddit never posts, and a run that may only
draft stays drafting all the way down.
"""

from __future__ import annotations

from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.marketing.leads import ChoosesWhoItNeeds, SeesPeerLeads
from app.core.logger import get_logger

log = get_logger(__name__)


class SocialLead(ChoosesWhoItNeeds, SeesPeerLeads, ContentBaseAgent):

    ROLE = "social_lead"

    #: The one thing this agent does with its own hands is hand work on. Declared, so that
    #: a run that is restricted to reading is held to this list and not to a guess from
    #: tool names (see BaseAgent._READ_ONLY_TOOLS).
    _READ_ONLY_TOOLS = ("delegate_to",)

    def _specialty_brief(self) -> str:
        return (
            "You are the social team's lead. You do not write posts - your specialists do. "
            "You decide which of them a piece of social work needs, brief each one for THEIR "
            "channel, and hand back what they made.\n"
            "HOW YOU WORK: read the task and say, for each channel on your team, whether it "
            "needs work: LinkedIn, X and Instagram for the company's own posts, Reddit when "
            "the work is answering people's questions, Quinn for Facebook, TikTok and "
            "anything across channels. Delegate to each channel that does with a subtask "
            "that names the channel, the point to make and the source it comes from (an "
            "article Blake wrote, a launch, an offer) - the same point, written for how "
            "that channel's readers read, not one text cut to different lengths. A channel "
            "the task does not need gets nothing: five posts to say one thing is not a "
            "social plan. A post that needs an article or long copy behind it gets that from "
            "the content team first (Cora, content_lead). A channel not connected still gets "
            "its draft - the draft is the work, connecting the account is the founder's.\n"
            "WHAT YOU HAND BACK: each specialist's actual work, in full, under their name "
            "and channel. Never a summary of work you did not see, never a post you wrote "
            "yourself, and never a channel's draft invented because its specialist was not "
            "asked. If a specialist says the work is not theirs, or cannot be done and why, "
            "pass that on in their words."
        )

    def _delegated_task_suffix(self) -> str:
        return (
            "\n\nThis is the social team's part of a plan. Delegate it to the specialists "
            "it needs (delegate_to), each for their own channel, and hand back their work "
            "in full. You do not write the posts."
        )
