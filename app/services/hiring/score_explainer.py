"""Why a candidate has the score they have, in words a recruiter can repeat.

Two different numbers sit on a candidate, they are produced by two different things, and
the board shows them side by side - which is exactly how people end up believing the AI
picked both:

  * The **ATS match %** is arithmetic. A checklist of must-have skills comes from the
    requisition, each one is looked for in the résumé text, and the percentage is
    matched ÷ total. No model decides it. A model is asked one narrow question inside it
    (does NestJS on this résumé cover the required Node.js?), and where that happened it
    is named, per skill, rather than folded silently into the number.
  * The **screen score /10** is a judgement. A model read the evidence against the role
    spec and returned a score with its reasons.

Nothing here recomputes either number - it reads what was recorded when the decision was
made. A candidate screened last month must keep explaining themselves with last month's
checklist, not today's, or the explanation is fiction. When a field was never written,
this says so instead of filling it in.
"""

from __future__ import annotations

from typing import Any

#: How the screen was produced, and what that means for how far to trust it.
_BY_LABEL: dict[str, str] = {
    "ats": "ATS checklist - no model involved",
    "tick": "AI screen, run automatically",
    "owner": "Screened by a person",
    "agent": "Screened by an HR agent",
}


def _sc(candidate: dict) -> dict:
    sc = candidate.get("scorecard")
    return sc if isinstance(sc, dict) else {}


def _profile(candidate: dict) -> dict:
    p = candidate.get("profile")
    return p if isinstance(p, dict) else {}


def _pct(part: int, whole: int) -> float | None:
    if not whole:
        return None
    return round(part * 100 / whole, 1)


def _evidence_used(candidate: dict) -> list[str]:
    """What the screen was allowed to read. Mirrors HiringTick._evidence - a candidate
    whose file never produced text must not appear to have been read."""
    profile = _profile(candidate)
    out: list[str] = []
    resume_text = (profile.get("resume_text") or profile.get("resume") or "").strip()
    if resume_text:
        out.append(f"Résumé text ({len(resume_text):,} characters)")
    elif isinstance(profile.get("resume_file"), dict) and profile["resume_file"].get("name"):
        out.append("Résumé file on record, but no text could be extracted from it")
    if (profile.get("cover_note") or "").strip():
        out.append("Cover note")
    if (profile.get("capabilities") or "").strip():
        out.append("Stated capabilities")
    links = [u for u in (profile.get("links") or []) if str(u or "").strip()]
    if links:
        out.append(f"{len(links)} link{'s' if len(links) != 1 else ''}")
    return out


def explain_ats(ats: dict | None) -> dict | None:
    """The checklist number, taken apart. None when no checklist was ever run."""
    if not isinstance(ats, dict) or not ats:
        return None

    policy = ats.get("policy") if isinstance(ats.get("policy"), dict) else {}
    strict = bool(policy.get("strict", True))
    try:
        bar = float(policy.get("minimum_must_match") if policy.get("minimum_must_match") is not None else 100)
    except (TypeError, ValueError):
        bar = 100.0

    explanation = ats.get("explanation") if isinstance(ats.get("explanation"), dict) else {}
    matched_rows = explanation.get("matched") or [
        {"skill": s, "how": "exact", "via": None} for s in (ats.get("matched_must") or [])
    ]
    missing_rows = explanation.get("missing") or [{"skill": s} for s in (ats.get("missed_must") or [])]
    adjacent_rows = explanation.get("adjacent") or [
        {"skill": k, "via": v} for k, v in (ats.get("adjacent_must") or {}).items()
    ]

    must_total = ats.get("must_total")
    matched_count = ats.get("must_matched_count")
    if must_total is None:
        must_total = len(matched_rows) + len(missing_rows)
    if matched_count is None:
        matched_count = len(matched_rows)
    value = ats.get("must_match_pct")
    value = round(float(value), 1) if value is not None else None
    passed = bool(ats.get("passed"))

    if ats.get("skipped"):
        return {
            "ran": False,
            "value_pct": None,
            "passed": True,
            "headline": "No skills checklist on this role",
            "why": ("This requisition has no must-have skills recorded, so there was "
                    "nothing to check a résumé against. Every applicant goes straight to "
                    "the AI screen. Add must-haves to the role to get a match score."),
            "steps": [],
            "matched": [], "missing": [], "adjacent": [], "nice": None,
        }

    steps: list[dict] = [{
        "n": 1,
        "title": "The checklist came from this role",
        "detail": (f"{must_total} must-have skill{'s' if must_total != 1 else ''} are recorded "
                   f"on this requisition. They are the role's own list - written when the role "
                   f"was scoped, or read once out of its job description. No default list is "
                   f"applied to any role."),
    }, {
        "n": 2,
        "title": "Each skill was looked for in the résumé",
        "detail": ("Plain text search over the résumé, cover note and links, including known "
                   "aliases (GA4 counts for Google Analytics, k8s for Kubernetes). This step is "
                   "arithmetic, not judgement: run it twice and it returns the same answer."),
    }]

    if adjacent_rows:
        credited = ", ".join(
            f"{r.get('via') or 'related experience'} → {r.get('skill')}" for r in adjacent_rows[:4])
        steps.append({
            "n": len(steps) + 1,
            "title": "Related stacks were credited by AI",
            "detail": (f"{len(adjacent_rows)} skill{'s' if len(adjacent_rows) != 1 else ''} the "
                       f"text search missed were credited because the résumé shows a closely "
                       f"related stack: {credited}. This is the one place a model touches this "
                       f"score, and every credit it gave is listed by name so you can overrule it."),
        })

    bar_text = ("every must-have is required (strict)" if strict
                else f"at least {bar:.0f}% of must-haves must match")
    steps.append({
        "n": len(steps) + 1,
        "title": "Compared against this role's bar",
        "detail": (f"{matched_count} of {must_total} matched"
                   + (f" = {value:.0f}%" if value is not None else "")
                   + f". The bar for this role: {bar_text}. "
                   + ("Result: PASS." if passed else
                      "Result: FAIL - they do not go to the AI screen on this checklist alone.")),
    })

    return {
        "ran": True,
        "value_pct": value,
        "matched_count": matched_count,
        "must_total": must_total,
        "passed": passed,
        "formula": (f"{matched_count} of {must_total} must-have skills matched"
                    + (f" = {value:.0f}%" if value is not None else "")),
        "bar_pct": 100.0 if strict else round(bar, 1),
        "strict": strict,
        "bar_explained": f"This role passes when {bar_text}.",
        "headline": ("Deterministic checklist" if not adjacent_rows
                     else "Deterministic checklist, with AI credit for related stacks"),
        "steps": steps,
        "matched": matched_rows,
        "missing": missing_rows,
        "adjacent": adjacent_rows,
        "nice": {
            "matched": explanation.get("nice_matched") or [
                {"skill": s} for s in (ats.get("matched_nice") or [])],
            "missing": explanation.get("nice_missing") or [
                {"skill": s} for s in (ats.get("missed_nice") or [])],
            "hit_rate_pct": (round(float(ats["nice_hit_rate"]) * 100, 1)
                             if ats.get("nice_hit_rate") is not None else None),
        },
        "summary": (explanation.get("summary") or "").strip() or None,
    }


def explain_screen(candidate: dict) -> dict | None:
    """The 0-10 screen, and who or what produced it. None when nobody has screened yet."""
    screen = _sc(candidate).get("screen")
    if not isinstance(screen, dict) or not screen:
        return None

    by = str(screen.get("by") or "").strip() or "unknown"
    awaiting = bool(screen.get("awaiting_human"))
    evidence = _evidence_used(candidate)
    machine = by in ("tick", "ats", "agent")

    steps: list[dict] = [{
        "n": 1,
        "title": "Evidence gathered",
        "detail": (("Read: " + "; ".join(evidence) + ".") if evidence else
                   "No readable evidence was found on this application."),
    }]
    if by == "ats":
        steps.append({
            "n": 2,
            "title": "Stopped at the checklist",
            "detail": ("The must-have skills did not clear this role's bar, so no AI screen "
                       "was run at all. The score is 0 because the screen never happened - "
                       "it is not a model's opinion of this person."),
        })
    else:
        steps.append({
            "n": 2,
            "title": "Read against the role spec",
            "detail": ("The evidence and the requisition's role spec went to a language model "
                       "with one instruction: judge only what the evidence shows, and treat "
                       "anything it does not mention as unknown rather than missing."),
        })
        steps.append({
            "n": 3,
            "title": "Score returned with its reasons",
            "detail": ("The model returned a 0-10 score, a pass/fail and the reasoning below. "
                       "A score with no reasoning behind it is discarded and the candidate is "
                       "left for a person, so every score you see here came with an argument."),
        })
    if awaiting:
        steps.append({
            "n": len(steps) + 1,
            "title": "Held for you, not rejected",
            "detail": ("This person failed the automatic screen. A machine may end an agent's "
                       "candidacy, but not a person's - so they are still in the pipeline and "
                       "the decision is yours."),
        })

    return {
        "value": screen.get("score"),
        "scale": 10,
        "by": by,
        "by_label": _BY_LABEL.get(by, "Recorded on the pipeline"),
        "is_machine": machine,
        "at": screen.get("at"),
        "awaiting_human": awaiting,
        "notes": (screen.get("notes") or "").strip() or None,
        "evidence_used": evidence,
        "headline": ("A model's opinion, written down" if machine and by != "ats"
                     else "No model ran" if by == "ats"
                     else "A person's judgement"),
        "steps": steps,
    }


def explain_interview(candidate: dict) -> dict | None:
    interview = _sc(candidate).get("interview")
    if not isinstance(interview, dict) or not interview:
        return None
    evidence = interview.get("evidence") if isinstance(interview.get("evidence"), dict) else {}
    return {
        "value": interview.get("score"),
        "scale": 10,
        "at": interview.get("at"),
        "notes": (interview.get("notes") or "").strip() or None,
        # An external agent's interview is a task it actually ran, which is a different
        # kind of evidence from a conversation and should not read as the same thing.
        "live_test": bool(evidence.get("test_task")),
        "test_task": (evidence.get("test_task") or None),
        "test_error": (evidence.get("error") or None),
    }


def explain_score(candidate: dict, requisition: dict | None = None) -> dict:
    """Everything behind the numbers on one candidate's card."""
    ats = _sc(candidate).get("ats")
    ats_out = explain_ats(ats if isinstance(ats, dict) else None)
    screen_out = explain_screen(candidate)
    interview_out = explain_interview(candidate)
    identity = _profile(candidate).get("identity_check")
    identity = identity if isinstance(identity, dict) else None

    # A score is only about the person if the document was. This belongs beside the
    # numbers rather than in a settings page somewhere: whoever is about to act on a
    # 92% should see, in the same glance, that the file it came from is disputed.
    if identity and identity.get("needs_human") and screen_out:
        screen_out = {**screen_out, "steps": screen_out["steps"] + [{
            "n": len(screen_out["steps"]) + 1,
            "title": "Read from a résumé that may not be theirs",
            "detail": (identity.get("detail") or "")
                      + " The score above describes whatever is in that file.",
        }]}

    if ats_out and ats_out.get("ran") and ats_out.get("value_pct") is not None:
        headline = {"label": "ATS match", "value": ats_out["value_pct"], "unit": "%",
                    "source": "checklist"}
    elif screen_out and screen_out.get("value") is not None:
        headline = {"label": "Screen score", "value": screen_out["value"], "unit": "/10",
                    "source": "ai"}
    else:
        headline = {"label": "Not scored yet", "value": None, "unit": "", "source": None}

    return {
        "candidate_id": candidate.get("id"),
        "name": candidate.get("name"),
        "stage": candidate.get("stage"),
        "role": (requisition or {}).get("title"),
        "headline": headline,
        "identity": identity,
        "ats": ats_out,
        "screen": screen_out,
        "interview": interview_out,
        "note": ("Both numbers are read back from what was recorded at the time of the "
                 "decision, not recomputed now. Anything that was never measured is shown "
                 "as unknown rather than filled in."),
    }


def compact_score_reason(candidate: dict) -> dict[str, Any] | None:
    """One line for the board card - the fuller breakdown is a click away."""
    ats = _sc(candidate).get("ats")
    if isinstance(ats, dict) and ats and not ats.get("skipped"):
        total = ats.get("must_total") or 0
        matched = ats.get("must_matched_count") or 0
        adjacent = len(ats.get("adjacent_must") or {})
        text = f"{matched} of {total} must-have skills matched"
        if adjacent:
            text += f" ({adjacent} credited via a related stack)"
        return {"source": "checklist", "text": text}
    screen = _sc(candidate).get("screen")
    if isinstance(screen, dict) and screen:
        by = str(screen.get("by") or "")
        return {
            "source": "ai" if by in ("tick", "agent") else "human",
            "text": ("Scored by an automatic AI screen of the résumé"
                     if by in ("tick", "agent") else "Screened by a person"),
        }
    return None
