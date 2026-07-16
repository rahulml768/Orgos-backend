"""
The contract every platform adapter must satisfy. Add Teams/Discord/WhatsApp by writing
one of these — the gateway and business logic don't change.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.messaging.events import InboundMessage


class PlatformAdapter(ABC):
    """Translates a platform's raw webhook into a canonical InboundMessage, and knows how
    to reply. Two responsibilities only: authenticity and translation."""

    @abstractmethod
    def verify(self, headers: dict, raw_body: bytes) -> bool:
        """Is this request genuinely from the platform (signature check)? Reject if not —
        the endpoint is public, so this is the security boundary."""

    @abstractmethod
    def parse(self, headers: dict, raw_body: bytes) -> InboundMessage | None:
        """Build a canonical InboundMessage from the raw request body, wiring its `reply`
        callback so the gateway can respond later.

        The adapter decodes the body itself — form, JSON, protobuf, whatever its platform
        speaks — because that choice is exactly the platform-specific knowledge the route
        must not carry. Return None for any payload that isn't a person asking us
        something: handshakes, message edits, the bot's own posts.
        """
