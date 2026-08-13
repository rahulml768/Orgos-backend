"""What an answer is FOR, in the one place both ways of answering pass through.

A founder can answer an open question two ways: by typing into the Alex page, or by
telling Alex in chat. Those are different code paths - `alex_controller` records it and
runs a capture pass; `CeoAgent._resolve_open_question` is the tool Alex calls herself -
and some answers are worth more than being marked answered.

The routing lived on only ONE of them. Answering in chat recorded the founder's competitor
list; answering the exact same question on the page closed it and threw the names away, and
nothing said so - the list stayed as empty as it was before they replied. The reply-address
answer had the same hole and would have failed the same way: the founder tells us which
address to send from, the question closes, and the next customer email asks again.

So the dispatch is here, and both call it. Same lesson as the content critic, which was
written, tested, and wired into a path production never took: a handler on one route is a
handler for the fraction of traffic that happens to use it.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)


def route_answer(company_id: str, question: dict, answer: str) -> dict:
    """Give the answer to whatever asked for it.

    Never raises: closing the question already succeeded by the time this runs, and a
    handler that fails must not turn a recorded answer into an error the founder sees.
    Returns what happened, for the log and for tests.
    """
    kind = (question or {}).get("subject_kind") or ""
    text = (answer or "").strip()
    if not text:
        return {"routed": False, "reason": "empty answer"}

    if kind == "competitors":
        return _competitors(company_id, text)
    if kind == "inbound_reply_address":
        return _reply_address(company_id, text)
    return {"routed": False, "reason": f"nothing listens for {kind!r}"}


def _competitors(company_id: str, answer: str) -> dict:
    """Names the founder gave. The only route in - we do not invent competitors, so
    closing the question without this leaves the brand profile positioned against nobody."""
    try:
        from app.services.competitor_intake import CompetitorIntake

        out = CompetitorIntake().record_from_answer(company_id, answer)
        if out.get("recorded"):
            log.info(f"answer routed: competitors - {out.get('names')}")
        return {"routed": bool(out.get("recorded")), "detail": out}
    except Exception as e:
        log.warning(f"answer routing failed for competitors: {e}")
        return {"routed": False, "reason": str(e)[:120]}


def _reply_address(company_id: str, answer: str) -> dict:
    """Which address a reply may be sent from. Recorded on the connected account, so the
    next customer who writes to the same mailbox does not produce the same question."""
    try:
        from app.services.reply_identity_service import ReplyIdentityService

        out = ReplyIdentityService().record_from_answer(company_id, answer)
        if out.get("recorded"):
            log.info(f"answer routed: reply address {out.get('address')} - "
                     f"{out.get('unblocked', 0)} email(s) unblocked")
        return {"routed": bool(out.get("recorded")), "detail": out}
    except Exception as e:
        log.warning(f"answer routing failed for reply address: {e}")
        return {"routed": False, "reason": str(e)[:120]}
