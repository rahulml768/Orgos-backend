"""Instagram - Quinn's machinery held to one channel (see social/base.py)."""

from app.agents.marketing.social.base import ChannelSocialSpecialist


class InstagramSpecialist(ChannelSocialSpecialist):
    ROLE = "instagram_specialist"
    PROVIDER = "instagram"
    LABEL = "Instagram"
