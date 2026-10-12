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
handler for the fraction of traffic that happens to use it.\n"""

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
    elif kind == "scheduling_confirm":
        out = _scheduling_confirm(company_id, question, text)
    elif kind == "company_site":
        out = _company_site(company_id, text)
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
        from app.services.content.competitor_intake import CompetitorIntake

        out = CompetitorIntake().record_from_answer(company_id, answer)
        if out.get("recorded"):
            log.info(f"answer routed: competitors - {out.get('names')}")
        return {"routed": bool(out.get("recorded")), "detail": out}
    except Exception as e:
        log.warning(f"answer routing failed for competitors: {e}")
        return {"routed": False, "reason": str(e)[:120]}


def _company_site(company_id: str, answer: str) -> dict:
    """What the founder pasted after we said we could not read their site.

    The question asks for exactly what the fact sheet is missing - what it is, what it
    costs, who it is for - and closing it without putting the answer there would leave the
    writers and the comment classifier as blind as before they replied.
    """
    try:
        from app.services.memory.company_knowledge_service import record_founder_text

        saved = record_founder_text(company_id, answer)
        log.info(f"answer routed: company_site - {'saved' if saved else 'not saved'}")
        return {"routed": bool(saved)}
    except Exception as e:
        log.warning(f"answer routing failed for company_site: {e}")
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
        from app.services.workflow.approval_service import ApprovalService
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


def _yes_no(answer: str) -> bool | None:
    """True for agreement, False for refusal, None when it is neither.

    None is a real answer and the important one: a reply that argues with the question
    ("yes but make it 4pm") has not answered it, and a confirmation flow that rounds that
    to yes books the thing they were pushing back on.
    """
    text = (answer or "").strip()
    if not text:
        return None
    messages = [
        {"role": "system",
         "content": "Something was proposed. Did this reply ACCEPT it, REFUSE it, or "
                    "neither? Any language, any phrasing, however brief.\n"
                    "A refusal is still a refusal when it is one word long. Shortness is "
                    "not ambiguity, and a reply telling you not to go ahead - or to "
                    "abandon the thing proposed - has refused it, not changed its terms.\n"
                    "NEITHER is only for a reply that leaves the proposal genuinely "
                    "undecided: it asks something back, or it accepts something OTHER than "
                    "what was proposed by changing its time, terms or scope - so agreeing "
                    "on condition of a different time has not accepted this one.\n"
                    "Answer with one word: YES, NO, or NEITHER."},
        {"role": "user", "content": text[:400]},
    ]
    # TWO PROVIDERS, for the reason every other model call here has two: the fast one is on
    # a free tier that runs out daily, and it has also started answering 404 for a model
    # that worked this morning. A single-provider call turns "the founder said yes" into
    # "unclear" for the rest of the day, and they get asked the same question until they
    # give up on the feature.
    from app.agents.ceo.agent import _llm_call, GROQ_MODEL

    for attempt in (
        lambda: _llm_call(False, model=GROQ_MODEL, messages=messages,
                          temperature=0, max_tokens=6),
        lambda: _llm_call(True, provider_override="cerebras", messages=messages,
                          temperature=0, max_tokens=16),
    ):
        try:
            said = (attempt().choices[0].message.content or "").strip().upper()
            if said:
                break
        except Exception as e:
            log.debug(f"yes/no attempt failed: {e}")
    else:
        # Unreadable is not agreement. Asking again costs a message; guessing yes costs the
        # founder a meeting they never accepted.
        log.warning("yes/no could not be read by any provider - treating as unclear")
        return None
    if said.startswith("YES"):
        return True
    if said.startswith("NO") and not said.startswith("NONE"):
        return False
    return None


def _scheduling_confirm(company_id: str, question: dict, answer: str) -> dict:
    """The founder's answer to "it is outside your working day - book it?".

    Yes books it and replies to the contact; no drops it and offers them other times. The
    question exists at all because the hour is theirs to give up - so silence is not taken
    as consent, and an answer that is neither is asked again rather than guessed at.
    """
    request_id = (question or {}).get("subject_id") or ""
    if not request_id:
        return {"routed": False, "reason": "no scheduling request on the question"}

    # ASKED, NOT PATTERN-MATCHED. A word list for "yes" is the one place this would quietly
    # fail: "theek hai", "chalo kar do", "go for it", "fine by me" are all agreement and
    # none of them contain the words a list would hold, while "no problem, book it" holds
    # the word that would read as refusal. What is being decided is whether somebody agreed,
    # which is a judgement about meaning.
    verdict = _yes_no(answer)
    if verdict is None:
        # Neither, or both - "yes but move it later" is not an answer to this question, and
        # booking on it would commit them to a time they were arguing with.
        return {"routed": False, "reason": "unclear",
                "reask": "Just to be sure - should I book that time outside your working "
                         "day, yes or no?"}
    yes = verdict

    try:
        from app.services.scheduling.scheduling_reply_service import SchedulingReplyService
        svc = SchedulingReplyService()
        return (svc.confirm_out_of_hours(company_id, request_id) if yes
                else svc.decline_out_of_hours(company_id, request_id))
    except Exception as e:
        log.warning(f"scheduling confirm failed: {e}")
        return {"routed": False, "reason": str(e)}


def _reply_address(company_id: str, answer: str) -> dict:
    """Which address a reply may be sent from. Recorded on the connected account, so the
    next customer who writes to the same mailbox does not produce the same question."""
    try:
        from app.services.inbox.reply_identity_service import ReplyIdentityService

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
