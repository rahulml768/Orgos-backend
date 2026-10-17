"""LinkedIn - Quinn's machinery held to one channel (see social/base.py)."""

from app.agents.marketing.social.base import ChannelSocialSpecialist


class LinkedInSpecialist(ChannelSocialSpecialist):
    ROLE = "linkedin_specialist"
    PROVIDER = "linkedin"
    LABEL = "LinkedIn"
