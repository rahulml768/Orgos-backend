"""X - Quinn's machinery held to one channel (see social/base.py)."""

from app.agents.marketing.social.base import ChannelSocialSpecialist


class TwitterSpecialist(ChannelSocialSpecialist):
    ROLE = "twitter_specialist"
    PROVIDER = "twitter"
    LABEL = "X"
