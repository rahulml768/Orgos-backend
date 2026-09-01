"""Alex - the chief of staff, and the tools that make up what she can do.

One agent, split across files because it had grown to eleven thousand lines in one. The
divide is by WHAT THE CODE IS, not by layer: her system prompt is English and lives with
the other English; her tool menu is data; the rest are groups of tools that share a
hazard - reaching outside, spending money, deciding who does the work.

    agent.py              the turn itself: the loop, the dispatcher, the streaming
    prompt.py             who Alex is, in her own words
    tools.py              the menu she is offered
    scheduling.py         calendar and meeting arrangement (reaches real people)
    integrations.py       is it connected, and may we act through it
    memory.py             what she already knows, and what arrives before she answers
    delegation.py         handing work to the team
    delegation_result.py  reading honestly what came back
    turn_steering.py      the corrections applied before a tool runs

`CeoAgent` composes the mixins. They are a split, never a hierarchy: one agent, one `self`,
and a tool in one file calls a tool in another exactly as it did when they shared a file.
"""

from app.agents.ceo.agent import CeoAgent  # noqa: F401
