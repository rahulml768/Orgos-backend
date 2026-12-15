"""The weekly AI visibility message: the score and its change, what was won and lost, where rivals stand."""
from __future__ import annotations

from app.services.ai_visibility import scoring

_LIST = 5


def compose(company: dict, current: dict, previous: dict | None) -> str:
    change = scoring.compare(current, previous)
    score = current.get("score")
    lines = [f"**AI visibility - week of {current.get('week_start')}**"]
    asked = list((current.get("engines") or {}).keys())
    answered = sorted(scoring.answering(current))
    if score is None:
        head = (f"No AI engine answered your {len(current.get('questions') or [])} buyer questions this week, "
                "so there is no score.")
    else:
        head = f"Named or cited in **{score:g}%** of AI answers to your {len(current.get('questions') or [])} buyer questions"
        # Said in the headline: a score from one engine of three read like the whole picture.
        if asked and len(answered) < len(asked):
            head += f", from {len(answered)} of the {len(asked)} engines asked ({', '.join(answered) or 'none'})"
        if change.get("comparable") and change.get("score_change") is not None:
            head += f" - {float(previous['score']):g}% last week ({change['score_change']:+g})."
        elif change.get("reason") == "the questions changed":
            head += " - the questions changed, so this is a new baseline."
        elif change.get("reason") == "different engines answered":
            head += " - not compared with last week, when different engines answered."
        else:
            head += " - this is the baseline."
    lines.append(head)
    insights = current.get("insights") or {}
    named = (insights.get("named_brands") or [])[:2]             # who actually wins these answers
    listed = insights.get("competitors") or []
    rivals = named or listed[:2]
    if rivals:
        ours = (current.get("brand_rates") or {}).get(str(company.get("name") or ""))
        you = f"You {ours}%" if ours is not None else "You"
        lines.append("Who the engines name: " + " · ".join([f"{r['name']} {r['rate']}%" for r in rivals] + [you]))
    if named and listed and not any(r["rate"] for r in listed):
        lines.append(f"None of your listed competitors ({', '.join(r['name'] for r in listed[:4])}) was named - "
                     "the engines answer these questions with other tools.")
    engines = [f"{name} {stats['visible_rate']}%" for name, stats in (current.get("engines") or {}).items()
               if stats.get("visible_rate") is not None]
    if engines:
        lines.append("By engine: " + " · ".join(engines))
    broken = [name for name, stats in (current.get("engines") or {}).items() if not stats.get("answered")]
    if broken:
        lines.append("Could not ask (every request failed): " + ", ".join(broken))
    if current.get("engines_not_connected"):
        lines.append("Not asked (no key connected): " + ", ".join(current["engines_not_connected"]))
    for label, items in (("Won this week", change.get("won")), ("Lost this week", change.get("lost"))):
        if items:
            lines.append(f"{label}:\n" + "\n".join(f"- {i['engine']}: {i['question']}" for i in items[:_LIST]))
    gaps = current.get("gaps") or []
    if gaps:
        lines.append("Competitors named instead of you:\n" + "\n".join(
            f"- {g['question']} - {', '.join(g.get('competitors_named') or [])}" for g in gaps[:_LIST]))
    ours = str(company.get("name") or "")
    share = [(b, v) for b, v in (current.get("share_of_voice") or {}).items() if v or b == ours][:5]   # named brands, and us
    if share:
        lines.append("Share of voice: " + " · ".join(f"{b} {v}%" for b, v in share))
    todo = fixes(insights)
    if todo:
        lines.append("**What to do to be named:**\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(todo, 1)))
    return "\n\n".join(lines)


def fixes(insights: dict) -> list[str]:
    """The steps, site access first: an engine that cannot read the site cannot cite it."""
    access = insights.get("site_access") or {}
    steps = []
    if access.get("blocked"):
        steps.append(f"Unblock {', '.join(access['blocked'])} in robots.txt - these engines cannot read your site.")
    if access.get("thin_without_js"):
        steps.append(f"Your homepage shows {access.get('words_without_js')} words without JavaScript; most AI "
                     "crawlers run none, so put the main text in the page's HTML (server-render it).")
    if access and not access.get("llms_txt"):
        steps.append("Add an llms.txt at your site's root: a short plain summary of what you sell and your key pages.")
    steps += [a["do"] for a in insights.get("actions") or []]
    if insights.get("cited_sites"):
        steps.append("Get mentioned on the sites the engines read for these questions: "
                     + ", ".join(insights["cited_sites"][:5]) + ".")
    return steps[:8]


def deliver(company: dict, current: dict, previous: dict | None) -> dict:
    """Chat, app and the updates email - once a week, so it is mailed every time."""
    from app.services.social.digest_delivery import deliver as send, titled
    body = compose(company, current, previous)
    return send(company["id"], company, body, header="", subject=titled(company, "AI visibility this week"),
                kind="ai_visibility", subject_id=str(company["id"]), chat_title="AI visibility",
                broadcast=False, chat_body=body, email=True) or {}
