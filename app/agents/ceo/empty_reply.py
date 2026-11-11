"""What Alex says when a turn ends with nothing written.

"Done - see the details below." is only true when there IS something below: a card, a file, a
draft the turn produced. Said over a turn that did nothing - "do nothing", a model that
returned an empty message, a tool call that was dropped - it tells the founder that work was
done when none was, and points them at details that do not exist.
"""

from __future__ import annotations


def empty_turn_reply(actions) -> str:
    """The reply for a turn that produced no text. Honest about whether anything happened."""
    if actions:
        return "Done - see the details below."
    return "I did not get a reply together for that - could you say it once more?"
