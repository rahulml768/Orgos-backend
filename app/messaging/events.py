"""Canonical, platform-neutral message types. No adapter imports these platforms;
these types are the only thing the gateway ever sees."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class Platform(str, Enum):
    SLACK = "slack"
    TEAMS = "teams"
    DISCORD = "discord"
    WHATSAPP = "whatsapp"


@dataclass
class InboundMessage:
    """A message from any chat platform, normalised.

    An adapter fills this in from its platform's payload. `reply` is how the adapter
    sends a follow-up back (Slack response_url, Teams reply, etc.) — the gateway calls it
    without knowing how it works. `workspace_id` identifies the platform workspace so we
    can map it to an OrgOS company.
    """
    platform: Platform
    workspace_id: str            # Slack team_id / Teams tenant / Discord guild
    user_id: str                 # who sent it, in the platform's id space
    text: str                    # the actual command / message text
    channel_id: str = ""
    user_name: str = ""
    # Send a delayed message back to where this came from. May be a no-op for platforms
    # that don't support async replies. Set by the adapter.
    reply: Callable[[str], None] = field(default=lambda _msg: None)
    raw: dict = field(default_factory=dict)   # original payload, for debugging


@dataclass
class OutboundReply:
    """The immediate response an adapter should return to the platform.

    `text` is shown right away (e.g. Slack's synchronous ack). `ephemeral` means only the
    sender sees it. Longer/slower work is delivered later via InboundMessage.reply.
    """
    text: str
    ephemeral: bool = True
