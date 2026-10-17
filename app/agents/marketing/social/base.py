"""The social team's channel specialists: LinkedIn, X, Instagram.

Each is Quinn's machinery - calendar, adaptation, queue, approval, publishing - held to ONE
channel. Nothing is copied: the class inherits her tools and her rules, and only narrows
what it may touch and who it says it is. So a fix to the shared pipeline reaches all of
them, and there is no second queue, second approval path or second publisher to drift.

Why they exist: a weekly plan gives work to people, and "social" as one person's job meant
one person for five channels - a LinkedIn post and an Instagram carousel are different
work with different readers, different rhythm and a different person to ask. Quinn stays
for what is not one of these channels (Facebook, TikTok) and for cross-channel work.
"""

from __future__ import annotations

from app.agents.marketing.quinn_prompt import SPECIALTY_BRIEF
from app.agents.marketing.social_media_manager import SocialMediaManager
from app.core.logger import get_logger

log = get_logger(__name__)

_OPENING = "You are Quinn, the Social Media Manager. Organic social only"
_CHANNELS = "LinkedIn, Instagram, Facebook, X, TikTok as OUR posts"

#: Names a channel is spelled with in a tool's arguments.
_SPELLINGS = {"twitter": "twitter", "x": "twitter", "x/twitter": "twitter",
              "linkedin": "linkedin", "instagram": "instagram", "ig": "instagram",
              "facebook": "facebook", "tiktok": "tiktok"}


def _channel_of(value) -> str | None:
    return _SPELLINGS.get(str(value or "").strip().lower())


class ChannelSocialSpecialist(SocialMediaManager):
    """Quinn's job on one channel."""

    PROVIDER = ""        # the integration id, as provider_connected() knows it
    LABEL = ""           # what the founder calls it

    def _specialty_brief(self) -> str:
        brief = SPECIALTY_BRIEF.replace(
            _OPENING, f"You are the {self.LABEL} Specialist on the social team. "
                      f"{self.LABEL} only").replace(_CHANNELS, f"{self.LABEL} as OUR posts")
        return brief + (
            f"\n\nYOUR CHANNEL IS {self.LABEL.upper()}, AND ONLY IT. Plan, write, adapt, "
            f"queue, reply and report for {self.LABEL} and nothing else. Work for another "
            "channel is its own specialist's - or Quinn's, for what has none - so say whose "
            "it is and stop; do not do it \"while you are here\". What suits this channel "
            "is not what suits the others: its readers, its length, how often, what earns a "
            "reply. Write for it, not a shorter or longer copy of something written for "
            "another.\n")

    def _connected_platforms(self) -> list[str]:
        out = [self.LABEL] if self.provider_connected(self.PROVIDER) else []
        if self.provider_connected("canva"):
            out.append("Canva")
        return out

    def _execute_extra(self, name: str, args: dict):
        # The brief says one channel; this is the part that holds when a model forgets it.
        # A tool asked to work on another channel answers with whose job that is, instead
        # of quietly doing it - a second specialist's drafts and queue entries would
        # otherwise appear under the wrong name.
        named = args.get("platforms")
        named = list(named) if isinstance(named, (list, tuple)) else [args.get("platform")]
        for item in named:
            channel = _channel_of(item)
            if channel and channel != self.PROVIDER:
                return (
                    {"success": False,
                     "error": (f"{item} is not {self.LABEL}. This specialist works on "
                               f"{self.LABEL} only - say that the {item} work belongs to its "
                               "own specialist (or to Quinn) and stop.")},
                    {"type": "error", "tool": name, "agent": self.ROLE})
        return super()._execute_extra(name, args)
