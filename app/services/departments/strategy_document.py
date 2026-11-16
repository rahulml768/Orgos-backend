"""The marketing strategy a founder asks for, written as one document they can act on.

Asked for "a full marketing strategy: ideal customer, positioning, messaging, channels and a
30-day roadmap", the director split it between the brand strategist and the campaign manager.
The founder got the brand profile table back, no channel ranking and no roadmap file, while
another product handed the same founder a complete strategy from the same website. The parts
only work together - the channels follow from where the customer is, and the roadmap from the
channels - so one writer drafts all of them, from everything onboarding already learned.
"""

from __future__ import annotations

import json

from app.core.logger import get_logger

log = get_logger(__name__)

TITLE = "Marketing strategy"

# Foundation documents worth reading. The earlier strategy is not one of them: a new strategy that
# starts from the old one repeats its mistakes.
_FOUNDATION_READ = ("product_information", "competitor_analysis", "brand_voice")

#: For the check that strips unsupported facts. Asked about this document without it, it read
#: every customer-profile bullet as a claim about real customers and blanked the profile.
_PROPOSALS = ("This is a strategy PROPOSAL: the customer profile, segments, where they spend time, "
              "channels, roadmap and objections describe who to go after and how - keep them. Remove "
              "only what is presented as already true about this company: a result, a customer it "
              "has, a guarantee, a price, a response time or an integration the evidence lacks.")

_PROMPT = """Write the marketing strategy for THIS company as one Markdown document a founder can act on
this week. What they asked for: {goal}

Use these sections, in this order, with these headings:

## 1. Ideal customer profile
**Primary:** a named segment, then bullets - Who; Stage; Trigger events (what happens just before they
go looking for this); Pain; Where they spend time (named communities, platforms and publications);
How they buy (self-serve or sales-led, how fast, what makes them wary).
**Secondary:** one more segment, in two or three bullets.
**Not a fit:** who to turn away, and why.

## 2. Positioning
A positioning statement written as: **For** ... **{name} is** ... **that** ... **unlike** ... , **{name}** ...
Then "Core differentiators": three to five numbered lines, each resting on a fact in the evidence.

## 3. Messaging framework
The umbrella message in one sentence. A table | Pillar | Headline | Proof points | with three or four
pillars. One line of angle per customer segment. "Objection handling": three or four objections a
buyer will raise, each with the answer. "Tone": from the brand voice in the evidence.

## 4. Channel prioritization
A ranked table | Rank | Channel | Why it fits this customer | Effort and cost | Owner | Needs | with five
to eight channels, best first. When "site_seo" is in the evidence, the organic search row's "Why it
fits" rests on what it measured - pages search engines can index, searches that already find the site,
phrases with measured monthly searches, whether the site comes up for them - and says demand is not
measured yet where nothing measured it. Owner is the exact name and role, from the team list, of the person
whose role does that work - social posts are the social media manager's, email programmes the email
marketing manager's, cold outreach the outreach specialist's, ads the ads manager's - or "Nobody yet".
The director plans and reviews and owns no channel. Needs names an account from "connectable" that must
be connected first, or "-" - never a new third-party tool to buy. Rank by where THIS customer actually
spends time, including channels nobody on the team runs yet (owner "Nobody yet"): people buying for
themselves are reached on visual social, video, creators' channels, the brand's own app, stores and
email long before a professional network; never rank a channel higher because a team member happens
to run it. Under the table, one line on what not to do yet, and why.

## 5. 30-day roadmap
"### Week 1: <theme>" to "### Week 4: <theme>", each with three to six bullets written as
"action - owner". When a four-week plan is in the evidence, keep its weeks and owners and add to it;
never write a second plan that competes with it.

## 6. How we will know it works
The numbers to count each week, and the one moment that shows a new customer got value (the
activation moment). Write a target only when the evidence states one; otherwise write
"target: yours to set".

## 7. Decisions we need from you
At most five short questions the evidence could not settle.

Rules:
- Say once, under the title, that the customer, channels and roadmap are proposals for the founder
  to confirm - not on every line.
- This document owns who we go after, the positioning, the messaging and the channels. The content
  strategy is written from it and owns topics, the publishing calendar and the search plan, so the
  roadmap names programme actions (set up, connect, launch, test, review) and the content it calls for
  ("the first two comparison pages - owner"), never a list of individual posts, titles or page fixes.
- A search volume, ranking, click, impression or traffic figure comes only from "site_seo", and its
  "web_results" are what a web search returns now, never a Google ranking.
- Never write the evidence's own field names (site_seo, web_results, public_knowledge, site_facts,
  foundation, connectable) in the document: say "the site crawl", "a web search" or "the site".
- The customer is who the PRODUCT is for, as the company describes itself. A business shown on the
  site as an example of the product at work is a demonstration, not the company's customer.
- Name a competitor only when the evidence names it. With none, describe the alternatives by kind
  (a single-task AI tool, a freelancer, doing it yourself), without names.
- Never invent a price, a count (of customers, integrations or anything else), a testimonial, a result,
  a response time or a guarantee. A proof point the evidence does not support is left out.
- Read who the customer is from how the site describes the problem it solves and the person it speaks
  to, not only from a "target audience" line.
- "public_knowledge" is what is widely published about a well-known company; use it for its range,
  channels, programmes and long-standing position, marked "(public knowledge)" where a line rests on it.
  For such a company the customer, positioning and messaging rest on that whole business; the products
  its home page features this week are current promotions, named only as what the site features now.
- Name a product, technology or programme only when a source names it; a name found only in our
  earlier drafts or the four-week plan is not used. Never propose a new discount, giveaway, price
  change or guarantee - ask it under "Decisions we need from you" instead.
- Ages, training or buying frequency and income are written only when the evidence states them.
- When a four-week plan's tasks do not fit a company of this size (re-designing a global brand's home
  page), keep its weeks and owners but say which tasks you would change, rather than repeating them.
- Owners come only from the team list. Never ask the founder for a password or credentials -
  accounts are connected on the Integrations page. Name a tool the company uses (a CMS, a CRM, a
  form builder) only when the evidence says they use it.
- An account is "already connected" only when it is in "connected"; every other channel's account is
  one to connect first, named under Needs.
- Plain, specific and in full sentences. No hype and no advice that would fit any company.

EVIDENCE:
{evidence}"""


def evidence(company_id: str) -> dict:
    """Everything the strategy may stand on: the onboarding read, the foundation documents and the plan."""
    from app.services.company import growth_plan_service as growth

    ev = growth.gather(company_id)
    ev["connectable"] = sorted(set(growth._CONNECTABLE.values()))
    try:
        from app.repositories.marketing_foundation_repository import MarketingFoundationRepository
        docs = MarketingFoundationRepository().list(company_id) or []
        ev["foundation"] = {d.get("document_key"): (d.get("content") or "")[:3000]
                            for d in docs if d.get("document_key") in _FOUNDATION_READ}
    except Exception as e:  # noqa: BLE001
        log.debug(f"strategy document: foundation not read: {e}")
        ev["foundation"] = {}
    try:
        from app.services.departments import founder_plan
        ev["four_week_plan"] = founder_plan.thread(company_id).get("plan")
    except Exception as e:  # noqa: BLE001
        log.debug(f"strategy document: plan not read: {e}")
        ev["four_week_plan"] = None
    return ev


def write(company_id: str, goal: str, *, foundation: dict | None = None,
          limit: int | None = None, extra: dict | None = None) -> str:
    """The strategy as Markdown, with any sentence the evidence does not support taken out; empty on failure.

    `foundation` hands in documents written moments ago and not saved yet (the onboarding run
    writes the strategy beside them); `limit` caps its length, since a foundation document is
    stored in at most 6000 characters. Longer than that after a second try, it is not used.
    """
    from app.services.departments.marketing_setup import (
        _rivals_last, names_as_sourced, possessive_name, remove_unsupported, source_rules, split_sources,
        write_markdown)

    ev = evidence(company_id)
    if foundation:
        ev["foundation"] = {k: str(v)[:3000] for k, v in foundation.items() if k in _FOUNDATION_READ}
    # Sources gathered in the same run that the store does not hold (public knowledge of the company,
    # the site's search data), beside the company's own facts.
    extra = {k: v for k, v in (extra or {}).items() if v}
    ev = {**{k: ev[k] for k in ("company", "site_facts") if k in ev}, **extra, **ev}
    name = str((ev.get("company") or {}).get("name") or "the company").strip()
    primary, drafts = split_sources(ev)
    # The four-week plan before the other drafts and the rivals' pages last: in the old order the
    # rivals' pages filled the length read and the plan was cut off, so the roadmap ignored it.
    own, rivals = _rivals_last(primary, [])
    plan = drafts.pop("four_week_plan", None)
    evidence_text = json.dumps({"sources": own, "our_earlier_drafts": {"four_week_plan": plan, **drafts},
                                "competitor_sources": rivals}, default=str, ensure_ascii=False)[:40000]
    sources_text = json.dumps(primary, default=str, ensure_ascii=False)
    prompt = _PROMPT.format(goal=goal.strip()[:600], name=name, evidence=evidence_text)
    prompt = prompt.replace("\n\nEVIDENCE:\n", "\n- " + source_rules() + "\n\nEVIDENCE:\n", 1)
    # The model overshoots a length it is given by a fifth or more - asked for 5800 it wrote 6972,
    # then 6443, and the founder got the short strategy - so it is asked for three quarters.
    target = int(limit * 0.75) if limit else 0
    if limit:
        prompt += (f"\nKEEP THE WHOLE DOCUMENT UNDER {target} CHARACTERS: tables kept to the columns "
                   "asked for, at most eight channel rows and six bullets a week, no repetition "
                   "between sections.")
    markdown, problem = "", ""
    for _ in range(3 if limit else 2):
        # A second try says what was missing: a model cannot see which heading it dropped.
        markdown = write_markdown(prompt + (f"\nYOUR PREVIOUS ANSWER WAS REJECTED: {problem}" if problem else ""),
                                  "", 16000)
        missing = [h for h in ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.", "## 6.", "## 7.")
                   if h not in markdown]
        too_long = bool(limit) and len(markdown) > limit
        if not missing and not too_long:
            break
        problem = ("these sections were missing: " + ", ".join(missing) if missing
                   else f"it was {len(markdown)} characters; write it in under {target}")
    if not markdown or (limit and len(markdown) > limit):
        return ""
    # Checked against sources only: a guarantee an earlier draft invented is still invented.
    checked = remove_unsupported({"marketing_strategy": markdown}, {
        k: primary.get(k) for k in ("company", "site_facts", "stated", "public_knowledge", "site_seo", "team",
                                    "connected", "competitor_research", "discovered_competitors")},
        note=_PROPOSALS)
    final = possessive_name(names_as_sourced(str(checked.get("marketing_strategy") or markdown), sources_text),
                            name, sources_text)
    return "" if limit and len(final) > limit else final
