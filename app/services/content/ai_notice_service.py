"""The notice an applicant is owed before an automated tool screens them.

NYC Local Law 144 requires telling candidates, before use, that an automated employment
decision tool will be used, WHICH job qualifications it assesses, and how to ask for an
alternative process. The EU AI Act adds a right to an explanation of a decision that
affects you. Most vendors satisfy this with a paragraph of boilerplate, because their
tool cannot actually say what it looks at.

This one can. The checklist is stored on the requisition, so the notice names the real
must-have skills this specific role is screened against, says which parts are arithmetic
and which are a model's judgement, and states plainly that a failing automatic screen on
a person is never a rejection - a human decides. Every sentence here is a claim the rest
of the codebase actually honours; nothing is aspirational, because a notice that
overstates the safeguards is worse than no notice at all.

The wording is deliberately readable by the person it is about, not by their lawyer.
"""

from __future__ import annotations

from app.services.hiring.ats_skills_screen import normalize_skills

#: Bumped when the wording changes, so a company can show which notice was live on the
#: day a given person applied.
#:
#: 2026-08-05b corrects a material misstatement. The first version said no software could
#: end an application by itself. That was written from the AI screen, which holds a person
#: for a recruiter - but the must-have skills checklist that runs BEFORE it rejects
#: outright, for people as well as agents. A notice that understates what the automation
#: does is worse than no notice: it is the document an applicant would be shown if they
#: ever asked how they were treated.
NOTICE_VERSION = "2026-08-05b"


def notice_for_role(requisition: dict | None, *, company_name: str | None = None) -> dict:
    """The applicant-facing notice for one role.

    Safe on a public endpoint: it reads the role's skill LABELS, which are the very thing
    the notice is required to disclose, and nothing else off the requisition. The
    screening bar (the pass threshold) is deliberately left out - publishing it would tell
    every applicant exactly what to claim, and the law asks what is assessed, not where
    the line sits.
    """
    req = requisition if isinstance(requisition, dict) else {}
    skills = normalize_skills(req.get("role_spec"))
    must = [s["label"] for s in skills.get("must") or []]
    nice = [s["label"] for s in skills.get("nice") or []]
    company = (company_name or "This employer").strip()

    if must:
        assesses = (
            "Your résumé is checked for the skills this role lists as required: "
            + ", ".join(must)
            + (". It also looks for helpful extras: " + ", ".join(nice) + "." if nice else ".")
        )
    else:
        assesses = (
            "This role has no fixed skills checklist. Your application is read as a whole "
            "against the description of the job.")

    return {
        "version": NOTICE_VERSION,
        "role_title": req.get("title"),
        "headline": "Automated screening is used on this application",
        "summary": (
            f"{company} uses software to read applications for this role. A skills "
            f"checklist can filter an application out automatically; everything after "
            f"that is decided by a person. You can ask for a human to review your "
            f"application instead."),
        "what_it_assesses": assesses,
        "assessed_skills": must,
        "helpful_skills": nice,
        "how_it_works": [
            {
                "title": "A skills checklist - and it can end an application",
                "detail": ("Your résumé text is searched for each required skill. The result "
                           "is a straightforward count: how many were found out of how many "
                           "are required. Run it twice and it gives the same answer. If you "
                           "do not meet the bar for this role, the application is closed at "
                           "this step without a person reading it - so if a required skill "
                           "is one you have under another name, say so in your application, "
                           "or ask for a human review."),
            },
            {
                "title": "A language model reads the rest",
                "detail": ("If a required skill is not found by name, a model is asked "
                           "whether something on your résumé already covers it - and what "
                           "it credited is recorded, so a recruiter can disagree with it. "
                           "A model also reads your application against the role and writes "
                           "a score out of ten with its reasons."),
            },
            {
                "title": "Past the checklist, a person decides",
                "detail": ("A low score from the model does not reject you. Applications "
                           "that clear the skills checklist but score poorly on the AI "
                           "screen are held for a human to read - the model is not "
                           "permitted to end a person's application on its own. The "
                           "checklist above is the only automatic step that can."),
            },
        ],
        "data_used": [
            "Your résumé and its text",
            "Anything you wrote in the application form, including your cover note",
            "Links you supplied",
        ],
        "data_not_used": [
            "Voluntary equal-opportunity answers, which are stored separately and are "
            "never shown to the screening tool or to the hiring team",
            "Your photograph, if your résumé contains one - only the text is read",
        ],
        "your_rights": [
            {
                "title": "Ask for a human to read it instead",
                "detail": ("You can ask for your application to be reviewed without the "
                           "automated screen, including the skills checklist. Reply to the "
                           "confirmation email you receive and say so - it does not count "
                           "against you. This matters most if a required skill is one you "
                           "have under a different name, or if your résumé is a scan the "
                           "software cannot read."),
            },
            {
                "title": "Ask why",
                "detail": ("You can ask which required skills were and were not found on "
                           "your résumé, and what the screen concluded."),
            },
            {
                "title": "Ask for your data to be deleted",
                "detail": ("You can ask for your application and résumé to be erased. What "
                           "is kept afterwards is an anonymous record that an application "
                           "existed, so that fairness reporting stays accurate."),
            },
        ],
        "accommodation": (
            "If you need an adjustment at any stage - to the application, the screening or "
            "an interview - say so in your application or reply to the confirmation email."),
    }


def notice_text(notice: dict) -> str:
    """The same notice as plain text, for an email or a printed record."""
    lines = [notice["headline"], "", notice["summary"], "", notice["what_it_assesses"], ""]
    lines.append("How it works")
    for step in notice["how_it_works"]:
        lines.append(f"- {step['title']}: {step['detail']}")
    lines.append("")
    lines.append("What is used")
    lines += [f"- {d}" for d in notice["data_used"]]
    lines.append("")
    lines.append("What is not used")
    lines += [f"- {d}" for d in notice["data_not_used"]]
    lines.append("")
    lines.append("Your rights")
    for right in notice["your_rights"]:
        lines.append(f"- {right['title']}: {right['detail']}")
    lines.append("")
    lines.append(notice["accommodation"])
    return "\n".join(lines)
