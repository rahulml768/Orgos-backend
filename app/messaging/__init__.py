"""
Platform-agnostic messaging - inbound commands from a chat platform into Zavorik AI.

The whole point of this package is that the business logic (turn a message into work
Alex does) never knows or cares which chat app it came from. A platform is just an
adapter at the edge:

    Slack / Teams / Discord / WhatsApp
              │  (adapter: verify + parse + reply)
              ▼
      canonical InboundMessage
              │
              ▼
        MessagingGateway  ── runs it through Alex, exactly like the web chat ──►  reply

Switching platforms means writing one new adapter. The gateway, and everything below it,
stays untouched. See adapters/base.py for the contract a new platform must satisfy.
"""
