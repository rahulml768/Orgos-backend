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


class MessageKind(str, Enum):
    """How the user reached us. Shapes the reply, not the logic.

    COMMAND is an explicit invocation (a slash command) - the platform is waiting on a
    synchronous response, and each one stands alone. MENTION and DIRECT are ordinary
    conversation (@bot in a channel, or a DM): nothing is waiting synchronously, and they
    carry a thread, so they get conversation memory.
    """
    COMMAND = "command"
    MENTION = "mention"
    DIRECT = "direct"


@dataclass
class InboundMessage:
    """A message from any chat platform, normalised.

    An adapter fills this in from its platform's payload. `reply` is how the adapter
    sends a follow-up back (Slack response_url, Teams reply, etc.) - the gateway calls it
    without knowing how it works. `workspace_id` identifies the platform workspace so we
    can map it to a Zavorik AI company.
    """
    platform: Platform
    workspace_id: str            # Slack team_id / Teams tenant / Discord guild
    user_id: str                 # who sent it, in the platform's id space
    text: str                    # the actual command / message text
    channel_id: str = ""
    user_name: str = ""
    kind: MessageKind = MessageKind.COMMAND
    # Conversation key. Messages sharing a thread_id are one conversation and share
    # memory. Empty means a one-off with no history (a slash command).
    thread_id: str = ""
    # A reply inside a channel thread that did NOT mention us. It only reaches the gateway
    # because it might be someone answering a question we posted in that thread; the
    # gateway checks and drops it if the thread isn't ours. Anything acting on this must
    # fail closed - treating an unknown thread as ours is the bot barging into a
    # conversation it was never part of.
    thread_reply: bool = False
    # The platform's unique id for this delivery, used to drop duplicates - chat platforms
    # retry webhooks, and a retried message must not run the work twice.
    event_id: str = ""
    # Send a delayed message back to where this came from. May be a no-op for platforms
    # that don't support async replies. Set by the adapter.
    reply: Callable[[str], None] = field(default=lambda _msg: None)
    # Tell the user we've seen it, however this platform expresses that (Slack adds an
    # emoji reaction; others may show a typing indicator). No-op where unsupported -
    # the gateway calls it without knowing which.
    ack: Callable[[], None] = field(default=lambda: None)
    # Show live progress while work runs. The first call posts a status line; later calls
    # update that same line in place, so one message morphs from "on it" through the steps
    # to the final answer, making multi-agent work visible. No-op where unsupported - a
    # platform that can't edit a message simply shows nothing until reply().
    progress: Callable[[str], None] = field(default=lambda _msg: None)
    # Send a produced file back to the conversation. Takes the path on disk and the name
    # it should arrive under. No-op where the platform has no notion of an attachment -
    # the gateway calls it without knowing, exactly like ack and progress. A deliverable
    # named in a reply but not attached is a file the person cannot open from where they
    # are, which on a phone means a file they do not have.
    send_file: Callable[[str, str], None] = field(default=lambda _path, _name: None)
    raw: dict = field(default_factory=dict)   # original payload, for debugging


@dataclass
class OutboundReply:
    """The immediate response an adapter should return to the platform.

    `text` is shown right away (e.g. Slack's synchronous ack). `ephemeral` means only the
    sender sees it. Longer/slower work is delivered later via InboundMessage.reply.
    Empty `text` means there is nothing to say synchronously - the platform gets a bare
    200 and the real answer arrives via `reply`.
    """
    text: str
    ephemeral: bool = True
