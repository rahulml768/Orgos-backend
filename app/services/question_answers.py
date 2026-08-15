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
        out = _competitors(company_id, text)
    elif kind == "inbound_reply_address":
        out = _reply_address(company_id, text)
    elif kind == "approval_edit":
        out = _approval_edit(company_id, question, text)
    else:
        return {"routed": False, "reason": f"nothing listens for {kind!r}"}

    # A handler may say the reply did not actually answer the question - "yes" to "which
    # address?". Only the handler can tell: for competitors, "we don't really have any" IS
    # an answer and the right thing to do with it is nothing, while for an address there is
    # no answer without the address. So the ask-again is opt-in, and carries its own new
    # wording - re-asking the sentence that just produced "yes" produces "yes" again.
    if out.get("reask"):
        _ask_again(company_id, question, out["reask"])
    return out


def _ask_again(company_id: str, question: dict, wording: str) -> None:
    """Put the question back, sharpened.

    Reopening rather than asking fresh, because the row is already there and its key is
    taken: `uq_open_questions_subject` has no "still open" predicate, so a new `ask` for the
    same subject collides with the answered row and is silently dropped. Reopening the row
    that exists is the only way the founder is ever asked again.
    """
    question_id = (question or {}).get("id")
    if not question_id:
        return
    try:
        from app.repositories.open_question_repository import OpenQuestionRepository

        if OpenQuestionRepository().reopen(question_id, company_id, wording):
            log.info(f"answer did not answer it - asked again: {wording[:60]}")
    except Exception as e:
        log.warning(f"could not re-ask the question: {e}")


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


def _approval_edit(company_id: str, question: dict, answer: str) -> dict:
    """The change a founder typed after tapping Edit on an approval card.

    Redrafts and leaves the approval PENDING. The reply they sent is an instruction, not a
    decision, and a phone is the last place a version nobody has read should be one tap from
    a customer's inbox - so the new draft goes back for approval like the first one did.

    Their own words are quoted back with it. Redrafting is the one step here they cannot
    see, and "here it is again" without saying what was changed asks them to diff two emails
    on a phone.
    """
    approval_id = (question or {}).get("subject_id") or ""
    if not approval_id:
        return {"routed": False, "reason": "no approval on the question"}
    try:
        from app.services.approval_service import ApprovalService
        updated = ApprovalService().revise_approval(
            approval_id, company_id, instruction=answer)
    except Exception as e:
        log.warning(f"approval edit failed: {e}")
        return {"routed": False, "reason": str(e)}

    if not updated:
        # Decided while they were typing, or nothing usable came back. Said plainly, because
        # silence here reads as the edit having been applied.
        return {"routed": False, "reason": "could not revise",
                "reply": "I couldn't change that one - it may already have been decided. "
                         "Open Zavorik AI → Approvals to check."}
    body = ((updated.get("payload") or {}).get("body") or "").strip()
    return {"routed": True, "revision": updated.get("revision_number"),
            "reply": f"Updated - you asked me to: {answer.strip()[:120]}\n\n"
                     f"{body[:700]}\n\nStill waiting on your approval."}


def _reply_address(company_id: str, answer: str) -> dict:
    """Which address a reply may be sent from. Recorded on the connected account, so the
    next customer who writes to the same mailbox does not produce the same question."""
    try:
        from app.services.reply_identity_service import ReplyIdentityService

        out = ReplyIdentityService().record_from_answer(company_id, answer)
        if out.get("recorded"):
            log.info(f"answer routed: reply address {out.get('address')} - "
                     f"{out.get('unblocked', 0)} email(s) unblocked")
        # `reask` is lifted out of the handler's detail rather than left inside it: the
        # dispatcher acts on it, and something the caller has to dig for is something the
        # next caller will not.
        return {"routed": bool(out.get("recorded")), "detail": out,
                **({"reask": out["reask"]} if out.get("reask") else {})}
    except Exception as e:
        log.warning(f"answer routing failed for reply address: {e}")
        return {"routed": False, "reason": str(e)[:120]}
