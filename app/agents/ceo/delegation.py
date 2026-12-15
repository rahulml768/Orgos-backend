"""Handing work to the team - and reading honestly what came back.

The largest group Alex has, and the one with the most ways to mislead somebody. Three
routes out (one specialist, a department's director, several teams in a session), plus the
machinery for teams that do not exist yet, plus the gate that asks the founder for what
only they can supply BEFORE anyone starts inventing it.

The recurring hazard is the same one `delegation_result` is built around, met earlier: a
run that produced nothing is indistinguishable from one that produced something, because
the specialist writes a confident paragraph either way. So the rules here are about not
STARTING on a lie - never delegating on a guessed brief, never spinning up a duplicate
team, never letting a specialist be handed work whose last step is not theirs to take.

Calls `_orch` and `_route`, which stay on CeoAgent. That is the mixin working as intended:
one agent, one `self`, and the split is about where the code is read, not who owns it.
"""

from __future__ import annotations

import json
import re
import time
import uuid

from app.agents.brief_checks import (
    LANDING_PAGE_FORBIDDEN_ROLES, LANDING_PAGE_OWNER_ROLE,
    correct_landing_page_role, landing_page_request, vague_visual_request,
)
from app.agents.tool_parse import strip_embedded_tool_markup
from app.agents.ceo.delegation_result import (
    _PUBLISH_CONNECT_PROVIDERS, _delegation_outcome, _delegation_user_instruction,
    _deliverable_filename, _filter_publish_connect_suggestions, _harvest_artifacts,
    _harvest_assets, _harvest_connect_suggestions, _harvest_community_reply,
    _harvest_hire_pipeline_actions, _harvest_hire_terms_intake, _harvest_social_posts,
    _harvest_community_inbox, _harvest_best_times, _harvest_evergreen,
    _harvest_articles, _harvest_tell_founder, TELL_FOUNDER_RULE, _has_publishable_draft,
    _has_real_deliverable, _slack_work_update,
)
from app.core.logger import get_logger
from app.utils.provider_utils import is_provider_connected, normalize_provider

log = get_logger(__name__)

#: Characters of a specialist's deliverable kept on its task and on the chat action: the whole report
#: or article. At 6,000 a twenty-row competitor list was saved stopping mid-word, "All entries are
#: **high c".
_DELIVERABLE_CHARS = 60000


def _whole_deliverable(output: str | None) -> str:
    """The deliverable without tool markup, whole; past the limit, cut at the last paragraph that fits."""
    text = strip_embedded_tool_markup(output or "")
    if len(text) <= _DELIVERABLE_CHARS:
        return text
    cut = text[:_DELIVERABLE_CHARS]
    end = cut.rfind("\n\n")
    return (cut[:end] if end > _DELIVERABLE_CHARS // 2 else cut).rstrip() + "\n\n…"


#: Two rules every joint plan is drafted and checked under. Measured on a Product Hunt launch
#: plan: an email tool with a sending limit and a booking link, on an account with nothing
#: connected, and "an early-access free trial for anyone who up-votes us" - which launch sites
#: forbid, and which gets a launch removed.
_JOINT_PLAN_RULES = (
    "TOOLS: name a tool or platform the work runs on (a CRM, an email sender, a scheduler, a "
    "booking link) only when it is in CONNECTED TOOLS or the founder named it; otherwise say "
    "what is needed ('an email tool to send from - not connected yet'). Never state a tool's "
    "limits, quotas or prices.\n"
    "PLATFORM RULES: never offer, or suggest offering, anything in exchange for votes, "
    "upvotes, reviews, ratings, likes or follows - Product Hunt, Reddit, review sites and app "
    "stores ban it and remove the listing. Do not ask for upvotes or votes at all, even "
    "without a reward - Product Hunt penalises it. Ask people to take a look and give honest "
    "feedback instead.\n"
    "ONE LAUNCH DATE: state the proposed date once and give every other timing relative to it "
    "(T-7, T-1, launch day, T+1) - never a second calendar date that can disagree with it. "
    "Every date falls on or after TODAY; 'next month' is the month that starts after TODAY.\n"
    "NO INVENTED COUNTS: a list size, a follower count or any other number about the company "
    "that the facts do not give goes in 'Needs your input' as a question - never guessed.\n"
    "BRAND DETAILS: colours, fonts and the company's name come from the facts supplied; never "
    "invent a hex code or a font, and never leave '[Your Company]' where the name is known. "
    "The company's website is the one in COMPANY - never another domain. Dates are worked "
    "out from TODAY. The plan is for the founder to read: no letter greeting or sign-off.\n"
    "FEWER BLANKS: an owner is the team member who did that part in the outputs below, never "
    "'[Owner]'; a date the founder did not give is proposed from TODAY and marked "
    "'(proposed)', never left as '[Date]'. Only money and facts that are the founder's alone "
    "stay open, and they go in the 'Needs your input' list rather than as blanks in the plan.")

#: An offer for a vote, a review or a like - see _JOINT_PLAN_RULES.
_VOTE_INCENTIVE = re.compile(
    r"(?i)(?:in exchange for|in return for|for (?:anyone|everyone|those|people|users|founders|"
    r"customers|supporters)(?: who| that)?)\s+(?:an?\s+|their\s+)?(?:up[-‐‑–]?vot|vot|review|rat(?:e|ing)|"
    r"lik(?:e|es|ing)|follow)")
#: A vote or review and a reward on one line: "your vote ... enters you for a giveaway".
_VOTE_WORD = re.compile(r"(?i)\b(?:up[-‐‑–]?)?vot(?:e|es|ed|ing)\b"
                        r"|\b(?:leave|write|post|give)\s+(?:us\s+)?(?:an?\s+)?(?:review|rating)s?\b")
_REWARD_WORD = re.compile(r"(?i)\b(?:giveaways?|prizes?|rewards?|perks?|discounts?|free|credits?|"
                          r"gifts?|bonus(?:es)?|swag|raffle)\b|enters? you")


def _work_item_state(result: dict, connect_suggestions: list, artifacts: list, assets: list) -> dict:
    """Written after the team answered: a delivered run is done - "in_progress" left every chat request open for weeks.
    A reply with no work in it is not delivered: "The tracking plan is fully detailed above" closed a request
    for a tracking plan that nobody wrote."""
    if (_delegation_outcome(result, connect_suggestions, artifacts, assets) != "delivered"
            or not _has_real_deliverable(result, artifacts, assets)):
        return {"status": "in_progress"}
    from datetime import datetime, timezone
    return {"status": "done", "completed_at": datetime.now(timezone.utc).isoformat()}


def work_title(dept_name: str, task: str, limit: int = 90) -> str:
    """A card title for delegated work: the first sentence of the request, cut at a word, never mid-word."""
    text = " ".join(str(task or "").split())
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0] or text
    if len(first) > limit:
        first = first[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    return f"[{dept_name}] {first}"


def _offers_for_votes(line: str) -> bool:
    return bool(_VOTE_INCENTIVE.search(line)
                or (_VOTE_WORD.search(line) and _REWARD_WORD.search(line)))


def _own_site_fixed(text: str, website: str) -> str:
    """Any '<our name>.<tld>' that is not our real host, put right: plans kept sending people
    to agentra.io and agentra.com, which belong to somebody else."""
    from urllib.parse import urlparse
    host = (urlparse(website if "://" in (website or "") else f"https://{website}").hostname
            or "").lower().removeprefix("www.")
    slug = host.split(".")[0] if host else ""
    if not text or len(slug) < 3:
        return text
    wrong = re.compile(rf"(?i)(?<![\w.-])(?:www\.)?{re.escape(slug)}\.(?:com|io|ai|co|app|net|org|live)\b")
    return wrong.sub(lambda m: host if m.group(0).lower().removeprefix("www.") != host else m.group(0), text)


_UP = r"up[-‐‑–\s]?vot"
#: Asks for a vote, as plans write them, and the ask that replaces each. Measured: "Would you
#: mind up-voting us?" in founder outreach and an "Up-vote on Product Hunt" button, both with
#: the rule against asking already in the prompt.
_VOTE_ASKS = (
    (re.compile(rf"(?i)\bwould you (?:mind|be able to|consider|like to) {_UP}ing us\??"),
     "Would you take a look and tell us what you think?"),
    (re.compile(rf"(?i)\b(?:please\s+)?(?:support|help) us with an? {_UP}e\b"),
     "take a look and share your feedback"),
    (re.compile(rf"(?i)\b(?:please\s+)?(?:give|leave|drop|send) us an? {_UP}e\b"),
     "take a look and share your feedback"),
    (re.compile(rf"(?i)\b(?:{_UP}e|vote) (?:for us |us )?on product hunt\b"), "See us on Product Hunt"),
    (re.compile(r"(?i)\bwe need your (?:up[-‐‑–\s]?)?votes?\b"), "we'd love your feedback"),
    (re.compile(rf"(?i)\b(?:please\s+)?(?:{_UP}e us|vote for us)\b"), "take a look"),
    (re.compile(rf"(?i)\b{_UP}e link\b"), "Product Hunt link"),
    (re.compile(r"(?i)\bvoting instructions\b"), "the Product Hunt link"),
)


def _feedback_not_votes(text: str) -> str:
    """The plan asking people to take a look rather than to vote. Counting votes is kept."""
    out = text or ""
    for pattern, ask in _VOTE_ASKS:
        out = pattern.sub(ask, out)
    if out != text:
        log.info("joint plan: asks for votes turned into asks for feedback")
    return out


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DAY = r"(?P<wd>(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*)\.?,?\s+"
_MON = r"(?P<mon>(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*)\.?"
_YEAR = r"(?:,?\s+(?P<year>20\d\d))?"
_DATED = (re.compile(_DAY + _MON + r"\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?\b" + _YEAR, re.I),
          re.compile(_DAY + r"(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+" + _MON + _YEAR, re.I))


def _weekdays_fixed(text: str, today=None) -> str:
    """Each 'Thursday Nov 21' given the weekday that date really falls on. A date with no year
    is the next one from today."""
    from datetime import date as _d
    today = today or _d.today()

    def fix(m: re.Match) -> str:
        try:
            month = _MONTHS.index(m.group("mon")[:3].lower()) + 1
            year = int(m.group("year") or today.year)
            when = _d(year, month, int(m.group("d")))
            if not m.group("year") and when < today:
                when = _d(year + 1, month, int(m.group("d")))
        except (ValueError, TypeError):
            return m.group(0)
        said = m.group("wd")
        right = when.strftime("%A") if len(said) > 3 else when.strftime("%a")
        return m.group(0) if said.lower() == right.lower() else right + m.group(0)[len(said):]

    out = text or ""
    for pattern in _DATED:
        out = pattern.sub(fix, out)
    return out


def _catalog_tools_marked(text: str, connected: list[str], request: str) -> str:
    """Any tool from our own connector catalog that the plan names, and that is neither
    connected nor named by the founder, marked as not connected. The review's own list of
    such tools came back empty on a plan that named "the existing email tool" by brand."""
    try:
        from app.data.integration_catalog import CONNECTOR_CATALOG
        from app.agents.marketing.social_media_manager import _SOCIAL_PLATFORMS
    except Exception:  # noqa: BLE001
        return text
    # A channel the audience is on ("a LinkedIn carousel") is not a tool the work runs on.
    channels = set(_SOCIAL_PLATFORMS) | {"x", "reddit", "youtube", "product_hunt", "producthunt"}
    have = " ".join([*(connected or []), request or ""]).lower()
    out = text or ""
    for entry in CONNECTOR_CATALOG:
        name = str(entry.get("name") or "").strip()
        ident = str(entry.get("id") or "").lower()
        if (len(name) < 4 or name.lower() in have or ident in have.replace(" ", "_")
                or ident in channels or name.lower().replace(" ", "_") in channels):
            continue
        out = re.sub(rf"(?<![\w.]){re.escape(name)}(?![\w])(?!\s*\(?\s*(?:-\s*)?not (?:yet )?connected)",
                     f"{name} (not connected yet)", out)
    return out


def _named_as_kinds(text: str, tools: list, connected: list[str], request: str) -> str:
    """Each named tool nobody connected or asked for, replaced by the kind of tool it is."""
    allowed = " ".join([*(connected or []), request or ""]).lower()
    out = text
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        name = str(t.get("name") or "").strip()
        kind = str(t.get("kind") or "a tool").strip()[:40]
        if len(name) < 3 or name.lower() in allowed or name.lower().replace(" ", "_") in allowed:
            continue
        out = re.sub(rf"(?<![\w.]){re.escape(name)}(?![\w])", f"{kind} (not connected yet)", out)
    # "Buffer/Hootsuite" became the same words twice.
    return re.sub(r"([^/\n]{3,80}?)(?:\s*/\s*\1)+", r"\1", out)


def _drop_vote_incentives(text: str) -> str:
    """The plan without any line that offers something for a vote, a review or a like."""
    if not text or not any(_offers_for_votes(line) for line in text.split("\n")):
        return text
    log.warning("joint plan: left out an incentive for votes or reviews")
    return "\n".join(line for line in text.split("\n") if not _offers_for_votes(line))


def _file_excerpts(company_id: str, artifacts: list[dict], limit: int = 6000) -> list[dict]:
    """The readable text of the files a run produced, within `limit` characters in all."""
    from app.services.analytics.research_deliverable_service import ResearchDeliverableService
    svc, out, seen, used = ResearchDeliverableService(), [], set(), 0
    for f in artifacts or []:
        rid = str((f or {}).get("report_id") or "")
        if not rid or rid in seen or used >= limit:
            continue
        seen.add(rid)
        try:
            doc = svc.read(company_id, rid) or {}
        except Exception as e:  # noqa: BLE001
            log.debug(f"file text not read for {rid}: {e}")
            continue
        text = str(doc.get("content") or "").strip()[:limit - used]
        if text:
            out.append({"title": doc.get("title") or f.get("title"), "content": text})
            used += len(text)
    return out


def _carry_content_quality(source: dict, target: dict) -> None:
    """Keep the writer's measured status through direct and department handoffs."""
    reports = []
    seen = set()

    def visit(value):
        if isinstance(value, dict):
            for report in value.get("content_quality") or []:
                if not isinstance(report, dict) or not report.get("user_note"):
                    continue
                key = (report.get("item"), report.get("text_sha256"))
                if key not in seen:
                    seen.add(key)
                    reports.append(report)
            for key in ("delegations", "result", "results"):
                visit(value.get(key))
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(source)
    if reports:
        target["content_quality"] = reports
        target["instruction"] = (target.get("instruction") or "") + (
            "\nShow the writer's final copy verbatim, then the exact content_quality "
            "user_note (one note suffices if all items are unmeasured). These estimates "
            "apply only to that exact copy. Never invent a percentage, certify human "
            "authorship or claim the 25-30% target was achieved when unmeasured. "
            "Respect an explicit copy-only/no-extra-notes request."
        )


#: A currency written into a field label - "(USD)", "(in dollars)", "($)". Removed from
#: money fields so the account's real currency can be put there instead.
_CURRENCY_IN_LABEL = re.compile(
    r"\s*\((?:in\s+)?(?:[A-Z]{3}|[$\u20b9\u20ac\u00a3\u00a5]|dollars?|rupees?|euros?|pounds?)"
    r"[^)]*\)\s*$",
    re.IGNORECASE)

#: One map, in app.core.money - the report that says what was SPENT needs the same answer
#: as the form that asks what to spend, and while they each kept their own copy, one of
#: them was wrong: the funnel report stamped "$" on an account that bills in rupees.
from app.core.money import SYMBOL as _CURRENCY_SYMBOL



#: Entries a specialist emits ABOUT its run rather than from it - see `_tools_run`.
_SPECIALIST_BOOKKEEPING = {
    "next_steps", "goal_measured", "metric_logged", "anomaly_detected", "error",
    "needs_clarification", "clarification_needed", "connect_tool_suggestion",
    "integrations_needed", "tool_action_draft", "status",
}


def _all_tools_used(result: dict) -> list:
    """Every tool a delegated run used, its own and its people's, to any depth.

    A team lead's own result lists only what the lead itself ran - delegating - so a reply
    full of its specialists' audit findings looked like a claim no tool could account for,
    and a "Correction: nothing was actually changed" was stamped under an answer that was
    entirely real.
    """
    seen = dict.fromkeys(result.get("tools_used") or [])

    def walk(delegations):
        for d in delegations or []:
            for tool in (d or {}).get("tools_used") or []:
                seen.setdefault(tool)
            walk((d or {}).get("delegations"))

    walk(result.get("delegations"))
    return list(seen)


def _tools_run(result: dict) -> int:
    """How many things the specialist actually DID - not what it said afterwards.

    Delegating has counted as evidence on its own: whatever Alex writes after handing work
    over is treated as grounded, because the specialist did the looking. Measured across
    fifty Google Ads asks, that is untrue often enough to matter - told "check this ad copy
    against Google's policy", the specialist ran nothing at all and the answer came back
    "checked, all headlines are policy-compliant, no trademark issues". Told "pause the old
    ad and run the new one", nothing ran and the answer described a new ad, with the
    headline it had invented.

    So the count travels with the delegation, and a specialist that ran nothing grounds
    nothing.
    """
    return len([a for a in (result.get("actions") or [])
                if str((a or {}).get("type") or "") not in _SPECIALIST_BOOKKEEPING])
def _gate_form(data: dict) -> dict:
    """The gate's answer as a form the founder can fill, or {} if it did not give one.

    Validated here rather than trusted, because this is model output being handed to a
    UI: a field with no key cannot be submitted, a 'choice' with no options renders as an
    empty row, and a form of eleven questions is the wall it was meant to replace.

    `known` is shown read-only above the fields - what we already have and are going on.
    It is the half that makes a short form honest: without it a founder cannot tell the
    difference between "we know your landing page" and "nobody thought to ask".
    """
    out_fields: list[dict] = []
    dropped: list[str] = []
    for raw in (data.get("fields") or [])[:6]:
        if not isinstance(raw, dict):
            continue
        # THE TEAM'S OWN DECISIONS NEVER REACH THE FOUNDER. Measured across three
        # differently-worded versions of the instruction above, the form kept asking for
        # a campaign name, a start date and an end date - three boxes standing between
        # the founder and the work, about which they had no opinion. Telling the model
        # not to ask did not hold; asking it to say WHOSE the field is, and dropping the
        # team's here, does - the same split that made the currency stop being wrong.
        #
        # Unmarked counts as the founder's. The two mistakes are not equal: one asks a
        # question that did not need asking, the other quietly decides something that was
        # theirs to decide.
        if str(raw.get("owner") or "founder").strip().lower() == "team":
            dropped.append(str(raw.get("label") or raw.get("key") or "?"))
            continue
        key = str(raw.get("key") or "").strip()
        label = str(raw.get("label") or "").strip()
        if not key or not label:
            continue
        kind = str(raw.get("type") or "text").strip().lower()
        if kind not in ("text", "choice", "number"):
            kind = "text"
        options = [str(o).strip() for o in (raw.get("options") or []) if str(o).strip()][:4]
        if kind == "choice" and len(options) < 2:
            # A choice of one is not a choice; let them type it instead of showing a
            # single chip that looks broken.
            kind = "text"
        if str(raw.get("unit") or "").strip().lower() == "money":
            # Stripped whatever it wrote, marked for the real one. Both halves matter: the
            # instruction not to write a currency is a request, and this is the part that
            # holds when the request does not.
            label = _CURRENCY_IN_LABEL.sub("", label).strip() or label
        field = {"key": key, "label": label, "type": kind,
                 "required": bool(raw.get("required"))}
        if str(raw.get("unit") or "").strip().lower() == "money":
            field["unit"] = "money"
        if kind == "choice":
            field["options"] = options
        out_fields.append(field)

    # Whether the model answered the schema at all, which is a different question from
    # what it decided. A form where nothing carries an owner looks identical to one where
    # everything is genuinely the founder's, and only one of those is worth arguing with.
    marked = sum(1 for r in (data.get("fields") or [])
                 if isinstance(r, dict) and str(r.get("owner") or "").strip())
    log.info(f"input-gate: {marked}/{len(data.get('fields') or [])} field(s) carried an owner")
    if dropped:
        log.info(f"input-gate: dropped {len(dropped)} field(s) the team can decide: "
                 f"{', '.join(dropped)[:120]}")
    out_fields = out_fields[:4]
    known = [str(k).strip() for k in (data.get("known") or []) if str(k).strip()][:6]
    if not out_fields and not known:
        return {}
    return {"fields": out_fields, "known": known}


class DelegationMixin:
    """Routes out to specialists, directors and multi-team sessions. Mixed into CeoAgent."""

    def _hold_waiting_work(self, out: dict, result: dict, agent, node: dict,
                           department: str, task: str, finishes: str = "") -> None:
        """Work that came back waiting on the founder stays open until they answer.

        Held only for work started from a chat - see waiting_work for why, and for what
        answering it does."""
        session = getattr(self, "_thread_id", None)
        try:
            from app.services.company.waiting_work import close_finished, from_run, note_for_alex
            said = getattr(self, "_current_user_message", "") or ""
            row = from_run(self.company_id, result, agent=agent, node=node,
                           department=department, task=task, session_id=session,
                           founder_said=said)
            if not row and not (result or {}).get("failed"):
                # Delivered without a gap: whatever this team was waiting on here is done -
                # and the request Alex named, wherever it was raised.
                close_finished(self.company_id, department=department,
                               session_id=session, founder_said=said, request_id=finishes)
        except Exception as e:
            log.warning(f"waiting work not held for {node.get('name')}: {e}")
            row = None
        if not row:
            return
        name = str(node.get("name") or "the team")
        # Not done: the work item stays open until the founder's answer finishes it, and
        # it is closed then (waiting_work.close_task) rather than left open for weeks.
        out["outcome"] = "awaiting_founder"
        task_id = out.get("saved_task_id")
        if task_id:
            try:
                from app.services.company.waiting_work import attach_task
                self._tasks.update(task_id, self.company_id,
                                   {"status": "in_progress", "completed_at": None})
                attach_task(self.company_id, row, str(task_id))
            except Exception as e:
                log.debug(f"waiting work item {task_id} not held open: {e}")
        out["waiting_on_founder"] = {"request_id": row.get("id"),
                                     "missing": (row.get("payload") or {}).get("missing")}
        out["instruction"] = (out.get("instruction") or "") + note_for_alex(row, name)

    def _make_alex_reply_fn(self, delegated_task: str):
        """Returns a reply callback so a specialist/director can ask Alex one clarifying question.
        Alex uses the cached company snapshot as context to answer decisively."""
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import GROQ_MODEL, GROQ_TEMPERATURE_CHAT, NEEDS_FOUNDER, _use_primary_provider, _llm_call, _snapshot_cache, _SNAPSHOT_TTL, _time
        company_id = self.company_id
        cached = _snapshot_cache.get(company_id)
        snapshot_text = getattr(self, "_company_snapshot", "") or (
            cached[1] if cached and _time.time() - cached[0] < _SNAPSHOT_TTL else "")
        # Alex was answering these from the snapshot and the task she wrote - never from
        # what the founder actually said. So a question the founder had already answered in
        # their own message came back as "only the founder knows this".
        job = getattr(self, "_job", None)

        def reply(question: str) -> str:
            job_block = job.render(viewer="Alex") if job is not None else ""
            # Lazy: ceo_agent imports this mixin, so a module-level import would close the
            # circle. Every name here is defined above that import, so this is safe.
            from app.agents.ceo.agent import GROQ_MODEL, GROQ_TEMPERATURE_CHAT, NEEDS_FOUNDER, _use_primary_provider, _llm_call
            msgs = [
                {
                    "role": "system",
                    "content": (
                        f"{snapshot_text}\n\n" if snapshot_text else ""
                    ) + (
                        "You are Alex, Chief of Staff. One of your team members is asking a quick "
                        "clarifying question about a task you just assigned them.\n\n"
                        "There are two kinds of question, and telling them apart is the whole job "
                        "here.\n\n"
                        "A JUDGEMENT question is yours to settle - tone, angle, format, which of "
                        "two reasonable approaches, how long it should be. Decide it. Pick the best "
                        "option rather than offering a menu, and answer in one or two lines.\n\n"
                        "A FACT question is about something only the founder knows and that is not "
                        "in the company snapshot above - who a specific person is, when a specific "
                        "meeting is, what was agreed in a conversation you weren't part of, an "
                        "address, a number, a name. You cannot answer those, and deciding them "
                        "anyway is the failure mode this instruction exists to stop: told to use "
                        "their judgement, the team member ships a template full of [Partner Name] "
                        "and [Date], which is not a draft, it is a form.\n\n"
                        "For a FACT question, reply with EXACTLY this and nothing else:\n"
                        f"{NEEDS_FOUNDER}: <the specific things the founder has to supply, as a "
                        "short comma-separated list>\n\n"
                        "Check the snapshot before you say that - if the answer IS there, it is not "
                        "a fact question, it is one you can answer."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        (f"{job_block}\n\n" if job_block else "")
                        + f"Task I assigned: {delegated_task[:600]}\n\n"
                        f"Team member asks: {question}"
                    ),
                },
            ]
            try:
                resp = _llm_call(_use_primary_provider(), model=GROQ_MODEL,
                                 messages=msgs, temperature=GROQ_TEMPERATURE_CHAT, max_tokens=180)
                return (resp.choices[0].message.content or "").strip() or (
                    f"{NEEDS_FOUNDER}: I could not verify the answer to: {question}")
            except Exception as e:
                log.warning(f"Alex reply_fn failed: {e}")
                return f"{NEEDS_FOUNDER}: I could not verify the answer to: {question}"

        return reply

    def _delegate_to_specialist(self, args: dict) -> tuple[dict, dict]:
        """Directly call a single specialist, skipping the department director."""
        dept_name = (args.get("department") or "").strip()
        role = (args.get("role") or "").strip().lower().replace("-", "_").replace(" ", "_")
        task = (args.get("task") or "").strip()
        if not dept_name or not role or not task:
            return ({"error": "department, role, and task are required"},
                    {"type": "error", "tool": "delegate_to_specialist", "message": "missing args"})

        # Landing/homepage ownership is code-enforced — prompt rules alone were ignored.
        if landing_page_request(task) and role in LANDING_PAGE_FORBIDDEN_ROLES:
            corrected = correct_landing_page_role(role) or LANDING_PAGE_OWNER_ROLE
            log.info(
                f"CeoAgent: landing-page ask re-routed {role} → {corrected}"
            )
            role = corrected
            if not dept_name or dept_name.lower() in ("", "none"):
                dept_name = "Marketing"
            elif "market" not in dept_name.lower():
                dept_name = "Marketing"

        # Writing is not publishing. A missing publish integration is a NOTE to attach to
        # finished work - never a reason to withhold it. This used to return early, so the
        # bare word "blog" in a brief aborted the whole delegation: the specialist never
        # ran, and the user who asked for 1,500 words got "connect WordPress first?"
        # instead. They were going to paste it in themselves. Do the work, then mention
        # the connection if publishing is what they actually wanted.
        # The same restore the department path does - see restore_named_platforms. A
        # specialist handed a task that lost a platform loses it just as completely.
        task = self.restore_named_platforms(task)
        missing_integrations = self._detect_missing_integrations(task)

        pre_flight_missing = self._detect_platforms_in_task(task)
        dept = self._find_dept_by_name(dept_name)
        _spec_ephemeral = False
        _spec_eph_session: str | None = None

        if not dept and not self.confirm_agent_creation:
            # Propose creating the agent first; do no work until the user confirms.
            return self._agent_creation_proposal(dept_name, task)

        if not dept:
            from app.services.company.ephemeral_agent_service import EphemeralAgentService
            _spec_eph_session = str(uuid.uuid4())
            try:
                _info = EphemeralAgentService().ensure_department(
                    self.company_id, dept_name, task, _spec_eph_session,
                )
                dept = _info["dept"]
                specialist = _info.get("primary_agent")
                _spec_ephemeral = True
                log.info(
                    f"Specialist: auto-created ephemeral dept '{dept_name}' "
                    f"session={_spec_eph_session[:8]}"
                )
            except Exception as _e:
                log.error(f"Specialist: failed to create ephemeral dept '{dept_name}': {_e}")
                installed = [d.get("name") for d in self._departments.get_by_company(self.company_id) if d.get("name")]
                return ({"error": f"{dept_name} not installed. Installed: {', '.join(installed)}"},
                        {"type": "error", "tool": "delegate_to_specialist"})
        else:
            specialist = None

        if not _spec_ephemeral:
            from app.repositories.agent_repository import AgentRepository
            arepo = AgentRepository()
            emps = arepo.get_by_department(dept["id"])
            specialist = next((e for e in emps if (e.get("role") or "").lower().replace("-", "_").replace(" ", "_") == role), None)
            if not specialist:
                specialist = next((e for e in emps if role in (e.get("role") or "").lower()), None)
            if not specialist:
                available = [e.get("role") for e in emps if e.get("role")]
                return ({"error": f"No '{role}' in {dept_name}. Available roles: {', '.join(available)}. "
                                  "Use delegate_to_department instead."},
                        {"type": "error", "tool": "delegate_to_specialist"})

        from app.agents.registry import agent_for

        if role == "creative_designer" and vague_visual_request(task):
            q = (
                "What should the image show, and where will you use it "
                "(e.g. LinkedIn post, blog header, ad creative)?"
            )
            return (
                {
                    "status": "needs_clarification",
                    "question": q,
                    "role": role,
                    "instruction": (
                        "The image request is too vague. Ask the user this ONE question in a friendly tone. "
                        "Do NOT delegate to Jordan yet. Do NOT say the image failed or ask if it's "
                        "'ready to publish'."
                    ),
                },
                {"type": "needs_clarification", "question": q, "role": role},
            )

        # One person was picked for what is a team's job: give it to the team's lead, who
        # splits it (see agents/marketing/leads.py). After the checks above, which are about
        # the role as it was asked for.
        if not _spec_ephemeral:
            from app.agents.marketing.leads import lead_for
            lead = lead_for(specialist, emps, task)
            if lead:
                log.info(f"Alex→specialist: {specialist.get('name')} ({role}) → team lead "
                         f"{lead.get('name')}")
                specialist = lead
                role = str(lead.get("role") or "").lower()

        log.info(f"Alex→specialist: {specialist.get('name')} ({role}): {task[:80]}")
        alex_id = "alex-live"
        node_id = str(uuid.uuid4())
        self._orch(event="node_start", id=node_id, parent_id=alex_id,
                   agent=specialist.get("name") or role, role=role.replace("_", " "),
                   department=dept["name"], task=task[:160], status="active")

        t0 = time.time()
        sub = agent_for(self.company_id, specialist, depth=1)
        sub._orch_emit = self._orch
        # Which chat this work belongs to, so work that finishes after the reply (a blog
        # series) can post into the same thread.
        sub._chat_session_id = getattr(self, "_thread_id", None)
        sub._orch_node_id = node_id
        # An unsupervised run's boundary has to survive the handoff, or delegating IS the
        # way around it - see EmployeeAgent._apply_restriction.
        sub._drafts_allowed = getattr(self, "_drafts_allowed", False)
        sub._hold_sends = getattr(self, "_hold_sends", False)
        sub._standing = getattr(self, "_standing", None)
        sub._restricted = (getattr(self, "_tools_override", None) is not None
                           or getattr(self, "_chat_readonly", False))
        sub._director_reply_fn = self._make_alex_reply_fn(task)
        # So a specialist's clarify shows "Alex -> Reese" with Alex's face, not a generic
        # "Director" the frontend can't map to an avatar.
        sub._director_name = "Alex"
        sub._director_role = "Chief of Staff"
        from app.agents.language_pref import (deliverable_language_block,
                                              founder_register)
        # The founder's own words carry the register - see
        # EmployeeAgent._report_register for what happens when it is inferred instead.
        founder_said = getattr(self, "_current_user_message", "") or ""
        sub._founder_register = founder_register(founder_said)
        # The founder's own words reach the specialist through the shared job file, which
        # carries them unrewritten to every agent on this request - not by being pasted
        # into this one delegation path. (That paste was added because Alex's tool argument
        # truncated "kisi ne pricing ke baare mein comment kiya, reply draft karo" down to
        # "reply draft karo" and Quinn asked for the comment instead of drafting. The job
        # file fixes that for every hop, including the ones this paste never reached.)
        sub._job = getattr(self, "_job", None)
        job = sub._job
        # Lazy: ceo_agent imports this mixin and base imports ceo_agent, so a module-level
        # import would close the circle - the same reason every other import here is lazy.
        from app.agents.base import _delivered_file_names
        specialist_label = f"{specialist.get('name') or role} ({role.replace('_', ' ')})"
        if job is not None:
            job.assign("Alex (chief of staff)", specialist_label, task)
        run_task = deliverable_language_block(founder_said, task) + task
        result = sub.run(run_task)
        if job is not None:
            job.deliver(specialist_label, (result.get("output") or ""),
                        _delivered_file_names(result))
        self._orch(event="node_done", id=node_id, duration_ms=int((time.time() - t0) * 1000))
        self._orch(event="node_done", id=alex_id)
        self._orch(event="activity", message="Done - Alex is writing your reply…")

        connect_suggestions = _harvest_connect_suggestions(result)
        connect_suggestions = self._merge_creation_tool_suggestions(task, connect_suggestions)
        hire_terms_intake = _harvest_hire_terms_intake(result)
        # Publish targets the task named that aren't connected: surface them NEXT TO the
        # finished draft, so the work still lands and the user simply learns they'd need
        # the connection for us to publish it for them.
        generated_assets = _harvest_assets(result)
        artifacts = _harvest_artifacts(result)
        social_posts = _harvest_social_posts(result)
        community_inbox = _harvest_community_inbox(result)
        best_times = _harvest_best_times(result)
        evergreen = _harvest_evergreen(result)
        # Strip WordPress/etc. offers unless a real prose draft exists (SEO xlsx/html ≠ draft).
        connect_suggestions = _filter_publish_connect_suggestions(
            connect_suggestions, artifacts,
        )
        _seen = {normalize_provider(cs.get("provider") or "") for cs in connect_suggestions}
        # Offer the connection only when this turn actually produced something that platform
        # could publish. Asked to optimise an existing page for a keyword, the founder got an
        # on-page checklist and a content brief - two spreadsheets - under a banner reading
        # "Connect WordPress if you want it published automatically - the draft is ready
        # either way". There was no draft, and a checklist is not a post. The claim was
        # false, and the setup it asked for was for a step nobody had reached.
        #
        # Whether a publish target is relevant is not a property of the request's wording -
        # which is what the classifier reads, and why it saw a website in "optimise this
        # page" - but of what came back. Prose is publishable; a spreadsheet of
        # recommendations and a rendered audit are things you act on, not things you post.
        if _has_publishable_draft(artifacts):
            for _p in missing_integrations:
                _np = normalize_provider(_p)
                if not _np or _np in _seen or _np not in _PUBLISH_CONNECT_PROVIDERS:
                    continue
                _seen.add(_np)
                connect_suggestions.append({
                    "type": "connect_tool_suggestion",
                    "provider": _np,
                    "reason": f"Connect {_p.replace('_', ' ')} if you want it published "
                              "automatically - the draft is ready either way.",
                })
        # Register deliverables in the company-wide documents registry.
        if artifacts:
            try:
                from app.core.container import container
                container.document.register_deliverables(
                    self.company_id, artifacts, department_id=dept["id"],
                    made_by=result.get("agent"), role=result.get("role"))
            except Exception as e:
                log.warning(f"deliverable registration failed: {e}")
        # Nudge Slack when real work landed (not a connect-prompt stub). Fire-and-forget.
        if (_has_real_deliverable(result, artifacts, generated_assets)
                and getattr(self, "_tools_override", None) is None):
            try:
                from app.services.social.slack_service import post_work_update
                from app.core.config import SLACK_WORK_CHANNEL
                who = specialist.get("name") or role.replace("_", " ")
                summary = _slack_work_update(who, task, result, artifacts, generated_assets)
                # Attach the deliverable itself as a downloadable file, so the channel has
                # the real output - not just a filename you can't open. Text deliverables
                # (copy, articles) live in result.output.
                output = (result.get("output") or "").strip()
                fname = _deliverable_filename(task) if output else ""
                post_work_update(self.company_id, summary, filename=fname,
                                 content=output, channel=SLACK_WORK_CHANNEL)
            except Exception:
                pass
        if pre_flight_missing:
            seen = {cs.get("provider") for cs in connect_suggestions}
            for p in pre_flight_missing:
                if p not in seen:
                    connect_suggestions.append({"type": "connect_tool_suggestion", "provider": p,
                                               "reason": f"Required to publish {p.replace('_', ' ')} content"})

        task_id = None
        _session = getattr(self, "_thread_id", None)
        try:
            row = self._tasks.create(self.company_id, {
                "title": work_title(dept["name"], task),
                "description": task,
                **_work_item_state(result, connect_suggestions, artifacts, generated_assets),
                "workspace_status": "active",
                "source": "delegation",
                "assigned_to": specialist.get("name"),
                "department_id": dept["id"],
                "thread_id": _session,
                "chat_session_id": _session,
                "output": {
                    "deliverable": _whole_deliverable(result.get("output")),
                    "agent": result.get("agent"),
                    "role": result.get("role"),
                    "delegations": result.get("delegations", []),
                    "assets": generated_assets,
                    "files": artifacts,
                    "social_posts": social_posts or [],
                    "community_inbox": community_inbox or {},
                    "best_times": best_times or {},
                    "evergreen": evergreen or {},
                },
            })
            task_id = row.get("id") if row else None
        except Exception as e:
            log.warning(f"Specialist audit task create failed: {e}")

        spec_result = {
            "department": dept_name, "specialist": specialist.get("name"), "role": role,
            "deliverable": strip_embedded_tool_markup(result.get("output") or ""),
            "saved_task_id": task_id,
            "connect_suggestions": connect_suggestions,
            "hire_terms_intake": hire_terms_intake,
            "assets": generated_assets,
            "files": artifacts,
            "outcome": _delegation_outcome(result, connect_suggestions, artifacts, generated_assets),
            "instruction": _delegation_user_instruction(
                result=result,
                connect_suggestions=connect_suggestions,
                artifacts=artifacts,
                generated_assets=generated_assets,
                specialist_name=specialist.get("name") or "",
                dept_name=dept_name,
            ),
        }
        self._hold_waiting_work(spec_result, result, sub, specialist, dept["name"], task,
                                finishes=str(args.get("finishes_request") or ""))

        _carry_content_quality(result, spec_result)

        # The work is in the files and the reply only names them: Alex told the founder to
        # "grant access" to Gia's AI-visibility report, and to paste Casey's cold email back.
        if artifacts and len(spec_result["deliverable"].strip()) < 400:
            excerpts = _file_excerpts(self.company_id, artifacts)
            if excerpts:
                spec_result["file_contents"] = excerpts
                spec_result["instruction"] = (
                    (spec_result.get("instruction") or "")
                    + "\n\nThe work is in the files, and their text is in `file_contents`. "
                      "Tell the founder what they say from it - never ask for access to, or a "
                      "copy of, a file the team just made.")

        # The same carry the department path does. A specialist's copy is lost exactly
        # as completely when `deliverable` is prose about it and the strings are absent.
        tell_founder = _harvest_tell_founder(result)
        if tell_founder:
            spec_result["tell_founder"] = tell_founder
            spec_result["instruction"] = (spec_result.get("instruction") or "") + TELL_FOUNDER_RULE
        if social_posts:
            spec_result["social_posts"] = social_posts
            spec_result["instruction"] = (
                (spec_result.get("instruction") or "")
                + "\n\nQUOTE `social_posts` EXACTLY. That is the deliverable, and every "
                  "check that matters already ran on those strings. Reproduce each one "
                  "verbatim under its platform - do not re-word it, do not add emoji or "
                  "markdown, do not merge two platforms into one caption. A post's "
                  "asset_id is ITS image and no other post's: one with no asset_id has "
                  "no image, and the honest line is to say so. Shown the Twitter "
                  "graphic a second time under the LinkedIn copy, a founder uploads it "
                  "at the wrong size to the wrong feed."
            )

        if _spec_ephemeral and _spec_eph_session:
            spec_result["session_id"] = _spec_eph_session
            spec_result["created_departments"] = [dept["name"]]
            spec_result["keep_prompt"] = (
                f"I just spun up a temporary {dept_name} agent for this task. "
                "After showing the deliverable, briefly tell the user these agents are temporary "
                "and the interface will let them choose to keep them permanently or discard them."
            )
            spec_action = {
                "type": "cross_department_coordinated",
                "departments": [dept["name"]],
                "created": [dept["name"]],
                "session_id": _spec_eph_session,
            }
        else:
            spec_action = {
                "type": "department_delegated", "department": dept_name,
                "agent": specialist.get("name"), "role": role,
                "task": task[:200], "task_id": task_id,
                "workspace_id": task_id,
                "chat_session_id": getattr(self, "_thread_id", None),
                "deliverable": _whole_deliverable(result.get("output")),
                "articles": _harvest_articles(result),
                "delegations": result.get("delegations") or [],
                "assets": generated_assets,
                "files": artifacts,
                "outcome": spec_result["outcome"],
                "tools_run": _tools_run(result),
                "changed_something": bool(result.get("changed_something")),
                "tools_used": _all_tools_used(result),
                "connect_providers": list({
                    cs.get("provider") for cs in connect_suggestions if cs.get("provider")
                }),
            }
            cr = _harvest_community_reply(result)
            if community_inbox is not None:
                spec_action["community_inbox"] = community_inbox
            elif cr:
                spec_action["community_reply"] = cr.get("reply")
                spec_action["needs_human_check"] = bool(cr.get("needs_human_check"))
                spec_action["community_reply_why"] = cr.get("why") or ""
                spec_action["community_reply_platform"] = cr.get("platform") or ""
            if tell_founder:
                spec_action["tell_founder"] = tell_founder
            if social_posts:
                spec_action["social_posts"] = social_posts
            if best_times is not None:
                spec_action["best_times"] = best_times
            if evergreen is not None:
                spec_action["evergreen"] = evergreen
            for inner in result.get("actions") or []:
                if isinstance(inner, dict) and inner.get("type") == "set_brand_strategy":
                    spec_action["brand_competitors"] = list(inner.get("competitors") or [])
                    break
            # Bubble SEO two-level report metadata so chat can render Executive / Deep Dive.
            for f in artifacts:
                if f.get("seo_preview") or f.get("report_variant"):
                    spec_action["seo_preview"] = f.get("seo_preview") or spec_action.get("seo_preview")
                    spec_action["report_variant"] = f.get("report_variant") or spec_action.get("report_variant")
                    if f.get("deep_dive_available") is not None:
                        spec_action["deep_dive_available"] = f.get("deep_dive_available")
            # Prefer deep-dive preview when both landed in one turn.
            for f in artifacts:
                if f.get("report_variant") == "seo_deep_dive" and f.get("seo_preview"):
                    spec_action["seo_preview"] = f["seo_preview"]
                    spec_action["report_variant"] = "seo_deep_dive"
                    spec_action["deep_dive_available"] = False


        return spec_result, spec_action

    def _delegate_to_department(self, args: dict) -> tuple[dict, dict]:
        dept_name = (args.get("department") or "").strip()
        task = (args.get("task") or "").strip()
        # department is optional - when empty (e.g. the unknown-tool fallback), the
        # right team is inferred from the task. Only the task is mandatory.
        if not task:
            return (
                {"error": "task is required"},
                {"type": "error", "tool": "delegate_to_department", "message": "missing args"},
            )

        # Destinations first - see restore_named_platforms. The gate below, the
        # director's decomposition and every specialist all read this string, so a
        # platform missing from it is missing from all of them.
        task = self.restore_named_platforms(task)

        # ── Dynamic integration gate ─────────────────────────────────────────
        missing_integrations = self._detect_missing_integrations(task)
        if missing_integrations:
            suggestions = []
            for provider in missing_integrations:
                suggestions.append({
                    "type": "connect_tool_suggestion",
                    "provider": provider,
                    "reason": f"Required to publish your {provider.replace('_', ' ')} content",
                })
            return (
                {
                    "status": "integrations_needed",
                    "missing": missing_integrations,
                    "task": task[:200],
                    # NOTHING RAN, SO NOTHING MAY BE ANNOUNCED. The old wording said to
                    # "offer the part you CAN still do now", and offering turned into
                    # claiming: measured twice on the same founder message, the turn ran no
                    # tools at all and replied "Instagram abhi connected nahi hai - main
                    # post ka copy aur image ready kar ke rakh raha hoon". No copy, no
                    # image, and a founder who left believing a draft was on its way.
                    # Refusing is honest. Narrating work that is not happening is not.
                    "instruction": (
                        f"NOTHING WAS MADE and nothing is being made right now. "
                        f"{', '.join(p.replace('_', ' ') for p in missing_integrations)} "
                        f"is not connected, so this was not started.\n"
                        "Say that in one line, name the platform, and point at the Connect "
                        "button below as the whole fix. Then ASK whether they want it built "
                        "anyway - assets are sometimes wanted for somewhere else - and stop "
                        "there until they answer.\n"
                        "Do NOT say you are preparing, drafting, getting ready, working on, "
                        "or lining anything up. None of it exists, and saying otherwise is a "
                        "promise this turn cannot keep."
                    ),
                    "connect_suggestions": suggestions,
                },
                {
                    "type": "integrations_needed",
                    "missing": missing_integrations,
                    "task": task[:100],
                },
            )

        # ── Pre-flight: detect platforms the task mentions (for post-delegation warning) ──
        pre_flight_missing = self._detect_platforms_in_task(task)

        dept = self._find_dept_by_name(dept_name)
        _is_ephemeral = False
        _eph_session: str | None = None
        _provisioning = False  # user asked only to CREATE the agent, not to do work
        _provision_existed = False  # provisioning, but the agent was already there

        # Is this a "create/add an agent" request (vs work to run)? The intent router
        # already classified this message (memoized - no extra LLM call), so reuse it.
        # Provisioning must work for ANY team, including seeded ones WITH a director -
        # otherwise 'add a presentation agent to Marketing' gets handed to the director,
        # who spins up a whole campaign (and dozens of calls).
        wants_provision = False
        try:
            wants_provision = self._route(
                getattr(self, "_current_user_message", "") or task
            ).action == "provision_agent"
        except Exception:
            pass

        # The named team didn't resolve - but before proposing a brand-new team,
        # route the task to an EXISTING installed team that covers it (a social/blog
        # task → the Marketing team we already have). Only genuinely new domains fall
        # through to creation. Skipped when the user is explicitly adding an agent,
        # and skipped for a catalog team (Marketing/Sales/…) that simply isn't
        # installed yet - that should be Install & run, not a hijack onto Sales.
        if dept is None and not wants_provision:
            from app.services.company.onboarding_service import match_core_department
            if not match_core_department(dept_name):
                routed = self._route_task_to_installed_dept(task)
                if routed:
                    dept = routed
                    log.info(
                        f"delegate: '{dept_name or '(none)'}' unmatched → routed to "
                        f"existing team '{dept['name']}'"
                    )

        if not dept and not self.confirm_agent_creation:
            # Don't build anything yet - propose creating the agent and wait for
            # the user to confirm via the "Create & run" button.
            return self._agent_creation_proposal(dept_name, task)

        from app.repositories.agent_repository import AgentRepository
        from app.agents.registry import agent_for

        # Does the matched team have a real director/manager node? Seeded teams
        # (Marketing, Sales, HR…) do - they coordinate their own curated roster.
        # A dynamically-grown team (whether still temporary OR kept/promoted) is a
        # FLAT list of specialists with NO director. For those, pick the RIGHT
        # specialist for THIS task - reuse a fitting agent or add one - so a Next.js
        # task never lands on the Database Engineer just because it's emps[0], and
        # so promoting ('Keep team') doesn't silently revert to that wrong routing.
        emps: list = []
        has_director = False
        if dept is not None:
            arepo = AgentRepository()
            emps = arepo.get_by_department(dept["id"])
            has_director = any(
                (e.get("node_type") in ("director", "manager", "team_lead"))
                or "director" in (e.get("role") or "").lower()
                for e in emps
            )

        # Provisioning forces the add-a-specialist path even for a director team.
        use_dynamic = dept is None or not has_director or wants_provision
        if use_dynamic:
            from app.services.company.ephemeral_agent_service import EphemeralAgentService
            _eph_session = str(uuid.uuid4())
            # Reuse the already-matched team's name so we don't re-resolve it to a
            # different/new department; otherwise let the service infer it.
            resolved_dept_name = dept["name"] if dept else dept_name
            try:
                _spec = EphemeralAgentService().ensure_specialist(
                    self.company_id, resolved_dept_name, task, _eph_session,
                )
                dept = _spec["dept"]
                director = _spec["agent"]
                # Only surface keep/discard when we actually created something new.
                _is_ephemeral = _spec["is_new_dept"] or _spec["is_new_agent"]
                _provisioning = wants_provision or bool(_spec.get("is_provisioning"))
                _provision_existed = _provisioning and not _spec.get("is_new_agent", True)
                if not _is_ephemeral:
                    _eph_session = None
                log.info(
                    f"Dynamic delegate → dept '{dept['name']}' agent '{director.get('name')}' "
                    f"(new_dept={_spec['is_new_dept']} new_agent={_spec['is_new_agent']})"
                )
            except Exception as _e:
                log.error(f"ensure_specialist failed for '{resolved_dept_name}': {_e}")
                installed = [
                    d.get("name") for d in self._departments.get_by_company(self.company_id)
                    if d.get("name")
                ]
                # THE TEAM IS OFTEN RIGHT THERE. This branch is reached when
                # `ensure_specialist` raised, not when a department is missing, and the
                # founder was told "we don't have a Marketing department" while sixteen
                # marketing agents sat in the roster. The list needed to catch that is
                # already in hand; checking it in code is the difference between an
                # honest error and a false statement about the founder's own workspace.
                if self._installed_match(dept_name, installed):
                    log.error(f"delegate: {dept_name} IS installed and ensure_specialist "
                              f"still failed - reporting the failure, not a missing team")
                    return (
                        {
                            "status": "delegation_failed",
                            "requested": dept_name,
                            "installed_departments": installed,
                            "instruction": (
                                f"The {dept_name} team IS set up on this workspace - say "
                                f"so. Something inside the hand-off failed just now, "
                                f"which is a fault on our side and not a missing team. "
                                f"Tell them plainly that the hand-off failed and you are "
                                f"trying again, and do NOT offer to create or install "
                                f"anything - they already have it."
                            ),
                        },
                        {"type": "delegation_failed", "department": dept_name},
                    )
                return (
                    {
                        "status": "department_not_installed",
                        "requested": dept_name,
                        "installed_departments": installed,
                        "instruction": (
                            f"Respond as Chief of Staff who knows this company. The user wants "
                            f"{dept_name} help but that AI team isn't installed yet. Installed teams: "
                            f"{', '.join(installed) or 'none'}. Acknowledge their goal first, mention "
                            "active teams, offer concrete help you can do now (research, pipeline plan, "
                            "tasks), or suggest adding the department - never say 'It looks like' or "
                            "'I can't directly'."
                        ),
                    },
                    {
                        "type": "department_unavailable",
                        "requested": dept_name,
                        "installed": installed,
                    },
                )
        else:
            # Team WITH a director (seeded Marketing, Sales, …) → the director
            # coordinates its curated roster as before. emps already fetched above.
            director = next(
                (e for e in emps if (e.get("node_type") == "director")
                 or "director" in (e.get("role") or "").lower()),
                emps[0],
            )

        # Pure provisioning request ("create a backend developer agent") - the team
        # member now EXISTS. Confirm it and STOP. Running the new agent on the
        # literal 'create an agent' sentence just produces a confused meta-reply
        # ("I can't create another agent…"), which is what the user saw.
        if _provisioning:
            return self._agent_provisioned_result(
                dept, director, _eph_session, _is_ephemeral, already_existed=_provision_existed,
            )

        log.info(f"Alex delegating to {dept['name']} director {director.get('name')}: {task[:60]}")
        alex_id = "alex-live"
        director_id = str(uuid.uuid4())
        self._orch(
            event="node_start",
            id=director_id,
            parent_id=alex_id,
            agent=director.get("name") or "Director",
            role=(director.get("role") or "director").replace("_", " "),
            department=dept["name"],
            task=task[:160],
            status="active",
        )
        self._orch(
            event="activity",
            message=f"Handing off to {dept['name']} - {director.get('name') or 'Director'} is coordinating…",
        )
        t0 = time.time()
        agent = agent_for(self.company_id, director)
        agent._orch_emit = self._orch
        agent._chat_session_id = getattr(self, "_thread_id", None)
        agent._orch_node_id = director_id
        agent._drafts_allowed = getattr(self, "_drafts_allowed", False)
        agent._hold_sends = getattr(self, "_hold_sends", False)
        agent._standing = getattr(self, "_standing", None)
        agent._restricted = (getattr(self, "_tools_override", None) is not None
                             or getattr(self, "_chat_readonly", False))
        agent._director_reply_fn = self._make_alex_reply_fn(task)
        agent._director_name = "Alex"
        agent._director_role = "Chief of Staff"
        # Founder's language + company lock travel with the task - specialists never see
        # the chat, only this string. Without it, Hinglish asks become English reports
        # and image models invent payments / other brands.
        from app.agents.language_pref import (deliverable_language_block,
                                              founder_register)
        # The founder's own words carry the register - see
        # EmployeeAgent._report_register for what happens when it is inferred instead.
        founder_said = getattr(self, "_current_user_message", "") or ""
        agent._founder_register = founder_register(founder_said)
        # This path never carried the founder's own words at all - the director, and every
        # specialist under it, worked from Alex's one-line paraphrase of them. The job file
        # carries the original to all of them, and their assignments back to each other.
        agent._job = getattr(self, "_job", None)
        job = agent._job
        from app.agents.base import _delivered_file_names
        director_label = f"{director.get('name') or 'Director'} " \
                         f"({(director.get('role') or 'director').replace('_', ' ')})"
        if job is not None:
            job.assign("Alex (chief of staff)", f"{director_label}, {dept['name']}", task)
        run_task = deliverable_language_block(founder_said, task) + task
        result = agent.run(run_task)
        if job is not None:
            job.deliver(director_label, (result.get("output") or ""),
                        _delivered_file_names(result))
        self._orch(
            event="node_done",
            id=director_id,
            duration_ms=int((time.time() - t0) * 1000),
        )
        self._orch(
            event="activity",
            message=f"{director.get('name') or 'Director'} finished - Alex is packaging the deliverable…",
        )
        self._orch(event="node_done", id=alex_id)
        self._orch(
            event="activity",
            message="Delegation complete - Alex is writing your reply…",
        )
        connect_suggestions = _harvest_connect_suggestions(result)
        connect_suggestions = self._merge_creation_tool_suggestions(task, connect_suggestions)
        hire_terms_intake = _harvest_hire_terms_intake(result)
        generated_assets = _harvest_assets(result)
        artifacts = _harvest_artifacts(result)
        social_posts = _harvest_social_posts(result)
        community_inbox = _harvest_community_inbox(result)
        best_times = _harvest_best_times(result)
        evergreen = _harvest_evergreen(result)
        # Add pre-flight detected missing platforms only when a real draft exists.
        if pre_flight_missing and _has_publishable_draft(artifacts):
            seen_providers = {cs.get("provider") for cs in connect_suggestions}
            for p in pre_flight_missing:
                np = normalize_provider(p)
                if p not in seen_providers and np in _PUBLISH_CONNECT_PROVIDERS:
                    connect_suggestions.append({
                        "type": "connect_tool_suggestion",
                        "provider": p,
                        "reason": f"Required to publish your {p.replace('_', ' ')} content",
                    })
        connect_suggestions = _filter_publish_connect_suggestions(
            connect_suggestions, artifacts,
        )
        # Register deliverables in the company-wide documents registry.
        if artifacts:
            try:
                from app.core.container import container
                container.document.register_deliverables(
                    self.company_id, artifacts, department_id=dept["id"],
                    made_by=result.get("agent"), role=result.get("role"))
            except Exception as e:
                log.warning(f"deliverable registration failed: {e}")
        # Nudge Slack when a department's real work landed. Fire-and-forget.
        if (_has_real_deliverable(result, artifacts, generated_assets)
                and getattr(self, "_tools_override", None) is None):
            try:
                from app.services.social.slack_service import notify
                from app.core.config import SLACK_WORK_CHANNEL
                files = ", ".join(a.get("name", "") for a in (artifacts or [])[:3])
                notify(self.company_id,
                       f":white_check_mark: *{dept_name} team* finished: {task[:120]}"
                       + (f"\nFiles: {files}" if files else ""),
                       channel=SLACK_WORK_CHANNEL)
            except Exception:
                pass

        # Audit trail: persist the department's work as a workspace task.
        task_id = None
        _session = getattr(self, "_thread_id", None)
        try:
            row = self._tasks.create(self.company_id, {
                "title": work_title(dept["name"], task),
                "description": task,
                **_work_item_state(result, connect_suggestions, artifacts, generated_assets),
                "workspace_status": "active",
                "source": "delegation",
                "assigned_to": director.get("name"),
                "department_id": dept["id"],
                "thread_id": _session,
                "chat_session_id": _session,
                "output": {
                    "deliverable": _whole_deliverable(result.get("output")),
                    "agent": result.get("agent"),
                    "role": result.get("role"),
                    "delegations": result.get("delegations", []),
                    "assets": generated_assets,
                    "files": artifacts,
                    "social_posts": social_posts or [],
                    "community_inbox": community_inbox or {},
                    "best_times": best_times or {},
                    "evergreen": evergreen or {},
                },
            })
            task_id = row.get("id") if row else None
        except Exception as e:
            log.warning(f"Could not save delegation audit task: {e}")

        tool_result = {
            "department": dept["name"],
            "agent": result.get("agent"),
            "deliverable": strip_embedded_tool_markup(result.get("output") or ""),
            "saved_task_id": task_id,
            "connect_suggestions": connect_suggestions,
            "hire_terms_intake": hire_terms_intake,
            "hire_pipeline_actions": _harvest_hire_pipeline_actions(result),
            "assets": generated_assets,
            "files": artifacts,
            "outcome": _delegation_outcome(result, connect_suggestions, artifacts, generated_assets),
            "instruction": _delegation_user_instruction(
                result=result,
                connect_suggestions=connect_suggestions,
                artifacts=artifacts,
                generated_assets=generated_assets,
                specialist_name=result.get("agent") or director.get("name") or "",
                dept_name=dept["name"],
            ),
        }
        self._hold_waiting_work(tool_result, result, agent, director, dept["name"], task,
                                finishes=str(args.get("finishes_request") or ""))

        _carry_content_quality(result, tool_result)

        # THE COPY ITSELF, NOT A SUMMARY OF IT. `deliverable` is the director's prose
        # about the run; the posts were written by the specialist and, missing from here,
        # never reached the reply at all. So a clean stored draft - length-checked,
        # markdown-stripped, emoji-stripped, claims-judged - was shown to the founder as
        # a third paraphrase with emoji and markdown in it, written by whoever spoke last.
        tell_founder = _harvest_tell_founder(result)
        if tell_founder:
            tool_result["tell_founder"] = tell_founder
            tool_result["instruction"] = (tool_result.get("instruction") or "") + TELL_FOUNDER_RULE
        if social_posts:
            tool_result["social_posts"] = social_posts
            tool_result["instruction"] = (
                (tool_result.get("instruction") or "")
                + "\n\nQUOTE `social_posts` EXACTLY. That is the deliverable, and every "
                  "check that matters already ran on those strings. Reproduce each one "
                  "verbatim under its platform - do not re-word it, do not add emoji or "
                  "markdown, do not merge two platforms into one caption. A post's "
                  "asset_id is ITS image and no other post's: one with no asset_id has "
                  "no image, and the honest line is to say so. Shown the Twitter "
                  "graphic a second time under the LinkedIn copy, a founder uploads it "
                  "at the wrong size to the wrong feed."
            )

        if _is_ephemeral and _eph_session:
            tool_result["session_id"] = _eph_session
            tool_result["created_departments"] = [dept["name"]]
            tool_result["keep_prompt"] = (
                f"I just spun up a temporary {director.get('field') or director.get('name') or dept['name']} "
                "agent for this task - they are not yet a permanent part of the org. "
                "After showing the deliverable, briefly tell the user these agents are temporary "
                "and the interface will let them choose to keep them permanently or discard them."
            )
            action = {
                "type": "cross_department_coordinated",
                "departments": [dept["name"]],
                "created": [dept["name"]],
                "session_id": _eph_session,
            }
        else:
            action = {
                "type": "department_delegated",
                "department": dept["name"],
                "agent": result.get("agent"),
                "role": result.get("role"),
                "task": task[:200],
                "task_id": task_id,
                "workspace_id": task_id,
                "chat_session_id": getattr(self, "_thread_id", None),
                "deliverable": _whole_deliverable(result.get("output")),
                "articles": _harvest_articles(result),
                "delegations": result.get("delegations") or [],
                "assets": generated_assets,
                "files": artifacts,
                "outcome": tool_result["outcome"],
                "tools_run": _tools_run(result),
                "changed_something": bool(result.get("changed_something")),
                "tools_used": _all_tools_used(result),
                "connect_providers": list({
                    cs.get("provider") for cs in connect_suggestions if cs.get("provider")
                }),
            }
            if tell_founder:
                action["tell_founder"] = tell_founder
            if social_posts:
                action["social_posts"] = social_posts
            if community_inbox is not None:
                action["community_inbox"] = community_inbox
            if best_times is not None:
                action["best_times"] = best_times
            if evergreen is not None:
                action["evergreen"] = evergreen
            for f in artifacts:
                if f.get("seo_preview") or f.get("report_variant"):
                    action["seo_preview"] = f.get("seo_preview") or action.get("seo_preview")
                    action["report_variant"] = f.get("report_variant") or action.get("report_variant")
                    if f.get("deep_dive_available") is not None:
                        action["deep_dive_available"] = f.get("deep_dive_available")
            for f in artifacts:
                if f.get("report_variant") == "seo_deep_dive" and f.get("seo_preview"):
                    action["seo_preview"] = f["seo_preview"]
                    action["report_variant"] = "seo_deep_dive"
                    action["deep_dive_available"] = False

        return tool_result, action

    @staticmethod
    def _module_offer(catalog: str, template: dict | None, task: str) -> dict:
        """For a team that comes in parts (Marketing): its parts, and the ones this request
        needs ticked. The card installs only what the owner leaves ticked - the full team of
        twenty-seven is not what a request for one LinkedIn post needs."""
        parts = (template or {}).get("modules")
        if not parts:
            return {}
        from app.services.departments.modules import suggest
        return {"modules": parts, "suggested_modules": suggest(catalog, task),
                "summary": (f"The {catalog} core team plus the parts this needs, ticked below - "
                            "installs permanently, then runs your request")}

    def _agent_creation_proposal(self, dept_name: str, task: str) -> tuple[dict, dict]:
        """Return a PROPOSAL to create a new agent / install a catalog team - no work yet.

        Catalog teams (Marketing, Sales, Finance, HR & People): emit Install & run so the
        founder clicks once, the full template installs, and the original ask runs on that
        team. Everything else keeps the ephemeral Create & run card.
        """
        from app.services.company.onboarding_service import (
            OnboardingService,
            resolve_core_department,
        )

        # The TASK goes in too. The department name is the model's own paraphrase
        # a moment earlier - "Content", "Growth" - while the task is what the
        # founder actually asked for, and it is the better evidence of who owns it.
        catalog = resolve_core_department(dept_name, task)
        if catalog:
            try:
                templates = OnboardingService().get_department_templates()
            except Exception as e:
                log.warning(f"get_department_templates failed: {e}")
                templates = []
            tmpl = next((t for t in templates if t.get("name") == catalog), None)
            tid = (tmpl or {}).get("id")
            if tid:
                # ONE CARD PER TEAM PER TURN. A request with two deliverables in it - "the
                # blog post AND the keyword plan" - delegates twice, and each delegation
                # arrived at the same missing team, so the founder got the same Install &
                # run button twice over. The second call still has to answer, or the model
                # will report the second half as done; it just must not draw the card
                # again.
                proposed = getattr(self, "_install_cards_shown", None)
                if proposed is None:
                    proposed = self._install_cards_shown = set()
                if catalog in proposed:
                    return (
                        {"status": "department_install_proposed",
                          "department": catalog,
                          "already_offered": True,
                          "instruction": (
                              f"The Install & run button for {catalog} is already on "
                              "screen from earlier this turn - do not describe it twice "
                              "and do not offer another one. This part of the request is "
                              "waiting on that same click. Nothing has run.")},
                        {"type": "note", "tool": "delegate", "department": catalog},
                    )
                proposed.add(catalog)
                return (
                    {
                        "status": "department_install_proposed",
                        "department": catalog,
                        "template_id": tid,
                        "instruction": (
                            f"We don't have the {catalog} team installed yet. Tell the user "
                            f"that plainly in one sentence, then point them at the Install & run "
                            f"button for {catalog} - clicking it installs the full team and runs "
                            "their request right away. Do NOT send them to the Departments page. "
                            "Do NOT claim any work is done - nothing has been installed or run yet."
                        ),
                    },
                    {
                        "type": "department_install_proposal",
                        "department": catalog,
                        "template_id": tid,
                        "display_name": catalog,
                        "summary": (
                            f"Full {catalog} team with its specialists - installs permanently, "
                            "then runs your request"
                        ),
                        "task": task,
                        "install_and_run": True,
                        **self._module_offer(catalog, tmpl, task),
                    },
                )

        from app.services.company.ephemeral_agent_service import EphemeralAgentService
        try:
            preview = EphemeralAgentService().preview_department(
                self.company_id, dept_name, task,
            )
        except Exception as e:
            log.warning(f"preview_department failed: {e}")
            preview = {
                "display_name": f"{dept_name.title()} Specialist" if dept_name else "Specialist",
                "department": dept_name,
                "summary": f"handle {dept_name.lower()} work" if dept_name else "handle this task",
                "needs_execution": False,
            }
        # When the caller didn't name a department, use the one the LLM inferred from
        # the task so the proposal card and copy read naturally (never an empty name).
        dept_name = dept_name or (preview.get("department") or "").strip() or "Specialist Team"
        display_name = preview.get("display_name") or f"{dept_name.title()} Specialist"
        summary = preview.get("summary") or f"handle {dept_name.lower()} work"
        return (
            {
                "status": "agent_creation_proposed",
                "department": dept_name,
                "display_name": display_name,
                "summary": summary,
                "instruction": (
                    f"We don't have a {dept_name} team yet. Tell the user this plainly, then "
                    f"propose creating {display_name} - who would {summary}. Ask if they'd like "
                    "you to create this agent to handle it. Do NOT claim any work is done - "
                    "nothing has been created or run yet. Keep it to 1-2 natural sentences; "
                    "the interface shows a Create button, so don't ask them to type 'yes'."
                ),
            },
            {
                "type": "agent_creation_proposal",
                "department": dept_name,
                "display_name": display_name,
                "summary": summary,
                "needs_execution": bool(preview.get("needs_execution")),
                "task": task,
            },
        )

    def _agent_provisioned_result(
        self, dept: dict, agent: dict, session_id: str | None, is_ephemeral: bool,
        *, already_existed: bool = False,
    ) -> tuple[dict, dict]:
        """Confirmation for a pure 'create an agent' request - the agent now exists
        and is ready, but NO work has been run. If a fitting agent was ALREADY on
        the team, we say so instead of creating a duplicate. Reuses the temporary-
        team keep/discard UI shape so a freshly-created agent can still be kept."""
        name = agent.get("name") or "Your new agent"
        title = agent.get("field") or (agent.get("role") or "specialist").replace("_", " ")

        if already_existed:
            self._orch(event="activity",
                       message=f"{title} ({name}) already on {dept['name']} - ready to use.")
            return (
                {
                    "status": "agent_already_exists",
                    "department": dept["name"],
                    "agent": name,
                    "role": title,
                    "instruction": (
                        f"Tell the user they ALREADY have a {title} ({name}) on the {dept['name']} "
                        "team, so there's no need to create another. Offer to put them to work - "
                        "ask what they'd like done. Do NOT claim a new agent was created. 1-2 "
                        "friendly sentences."
                    ),
                },
                {
                    "type": "agent_already_exists",
                    "department": dept["name"],
                    "agent": name,
                    "role": title,
                },
            )

        self._orch(event="activity", message=f"{name} ({title}) created and ready on {dept['name']}.")
        tool_result = {
            "status": "agent_created",
            "department": dept["name"],
            "agent": name,
            "role": title,
            "instruction": (
                f"Tell the user their new {title}, {name}, has been created and is ready on the "
                f"{dept['name']} team. Ask what they'd like {name} to work on first. Do NOT produce "
                "any deliverable or claim work was done - nothing has been run yet. Keep it to "
                "1-2 friendly sentences."
            ),
        }
        action: dict = {
            "type": "agent_provisioned",
            "department": dept["name"],
            "agent": name,
            "role": title,
        }
        if is_ephemeral and session_id:
            # Same fields the cross-department flow uses so the frontend renders the
            # 'New team created - Keep team / Discard' card for this new agent.
            tool_result["session_id"] = session_id
            tool_result["created_departments"] = [dept["name"]]
            tool_result["keep_prompt"] = (
                f"I just created a temporary {title} ({name}) for you - not yet a permanent part "
                "of the org. After confirming, tell the user they can keep this agent permanently "
                "or discard it via the interface."
            )
            action.update({
                "type": "cross_department_coordinated",
                "departments": [dept["name"]],
                "created": [dept["name"]],
                "session_id": session_id,
            })
        return tool_result, action

    def _coordinate_departments(self, args: dict) -> tuple[dict, dict]:
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import GROQ_MODEL, GROQ_TEMPERATURE_CHAT, _use_primary_provider, _invalidate_snapshot, _llm_call
        from app.services.company.ephemeral_agent_service import EphemeralAgentService

        task = (args.get("task") or "").strip()
        dept_names: list[str] = [d for d in (args.get("departments") or []) if d]
        if not task or not dept_names:
            return (
                {"error": "task and departments are required"},
                {"type": "error", "tool": "coordinate_departments"},
            )

        # Guard: coordinate is heavy and terminal - never run it twice in one request
        # (the fast-path runs it, and a stray Phase-1 tool call must not re-run all
        # the teams). Return the first run's result if called again.
        prior = getattr(self, "_coordinate_result", None)
        if prior is not None:
            log.info("coordinate_departments called again this request - returning prior result")
            return prior

        session_id = str(uuid.uuid4())
        es = EphemeralAgentService()

        # 1. Ensure every department exists (create ephemeral if missing).
        dept_infos: list[dict] = []
        created_names: list[str] = []
        unresolved: list[str] = []
        for name in dept_names:
            try:
                info = es.ensure_department(self.company_id, name, task, session_id)
                dept_infos.append(info)
                if info["is_new"]:
                    created_names.append(info["dept"].get("name") or name)
                    log.info(f"coordinate_departments: created ephemeral dept '{name}'")
            except Exception as e:
                log.error(f"coordinate_departments: failed to ensure '{name}': {e}")

                unresolved.append(name)

        if unresolved:
            return (
                {"error": "Could not resolve departments: " + ", ".join(unresolved)},
                {"type": "error", "tool": "coordinate_departments"},
            )

        if not dept_infos:
            return (
                {"error": "Could not resolve any departments"},
                {"type": "error", "tool": "coordinate_departments"},
            )

        # 2. Pull 1-2 relevant SPECIALISTS from each team into a live working
        # session and have them actually DISCUSS the shared seam - genuine
        # specialist-to-specialist cross-talk, not just directors handing off.
        from app.repositories.agent_repository import AgentRepository
        arepo = AgentRepository()

        participants: list[dict] = []
        for info in dept_infos:
            dept = info["dept"]
            dname = dept.get("name") or "Team"
            roster = arepo.get_by_department(dept["id"]) or []
            for node in self._select_specialists(task, dname, roster):
                participants.append({"node": node, "dept": dname,
                                     "node_id": str(uuid.uuid4())})
        # Every team needs representation, even when another team supplies two specialists.
        for info in dept_infos:
            dname = info["dept"].get("name") or "Team"
            if not any(p["dept"] == dname for p in participants):
                ag = info.get("primary_agent")
                if ag:
                    participants.append({"node": ag, "dept": dname,
                                         "node_id": str(uuid.uuid4())})

        missing = [info["dept"].get("name") or "Team" for info in dept_infos
                   if not any(p["dept"] == (info["dept"].get("name") or "Team")
                              for p in participants)]
        if missing:
            return (
                {"error": "No available agents for departments: " + ", ".join(missing)},
                {"type": "error", "tool": "coordinate_departments"},
            )

        def _pname(p): return p["node"].get("name") or "Specialist"
        def _prole(p): return (p["node"].get("role") or "specialist").replace("_", " ")

        roster_line = ", ".join(f"{_pname(p)} ({_prole(p)}, {p['dept']})" for p in participants)
        self._orch(event="activity",
                   message=f"Bringing {len(participants)} specialists into a working session: {roster_line}")
        for p in participants:
            self._orch(event="node_start", id=p["node_id"], parent_id="alex-live",
                       agent=_pname(p), role=_prole(p), department=p["dept"],
                       task=task[:140], status="active")

        def _persona(p) -> str:
            field = p["node"].get("field") or p["node"].get("system_prompt") or _prole(p)
            return (f"You are {_pname(p)}, {_prole(p)} on the {p['dept']} team. "
                    f"Your expertise: {str(field)[:400]}. You're in a LIVE cross-team working "
                    "session with specialists from other teams. Speak in first person, be concrete "
                    "and brief, and focus on the SEAM where your work meets theirs.")

        def _speak(p, prompt: str, max_tokens: int) -> str:
            # Lazy: ceo_agent imports this mixin, so a module-level import would close the
            # circle. Every name here is defined above that import, so this is safe.
            from app.agents.ceo.agent import GROQ_MODEL, GROQ_TEMPERATURE_CHAT, _use_primary_provider, _llm_call
            try:
                r = _llm_call(_use_primary_provider(), model=GROQ_MODEL,
                              messages=[{"role": "system", "content": _persona(p)},
                                        {"role": "user", "content": prompt}],
                              temperature=GROQ_TEMPERATURE_CHAT, max_tokens=max_tokens)
                return (r.choices[0].message.content or "").strip()
            except Exception as e:
                log.warning(f"collaborate speak failed for {_pname(p)}: {e}")
                return ""

        def _others_line(p) -> str:
            return "; ".join(f"{_pname(q)} ({_prole(q)}, {q['dept']})"
                             for q in participants if q is not p) or "the other team"

        # Ground the discussion in the company's REAL facts. The lightweight _speak
        # calls don't carry the agents' memory tools, so pull relevant memory here -
        # otherwise the specialists just invent specifics and present fiction as fact.
        _mem = self._task_grounding(task)
        # These specialists are the furthest from the founder in the whole system: they run
        # as bare LLM calls on "Shared task: <Alex's paraphrase>", with no agent loop, no
        # tools and no prompt of their own. The job file is the only thing that puts the
        # founder's actual sentence in front of them.
        _job = getattr(self, "_job", None)
        if _job is not None:
            for p in participants:
                _job.assign("Alex (chief of staff)",
                            f"{_pname(p)} ({_prole(p)}, {p['dept']})", task)
        _job_block = _job.render() if _job is not None else ""
        ground = (f"{_job_block}\n\n" if _job_block else "") + (
            ("KNOWN COMPANY FACTS (treat as ground truth):\n" + _mem + "\n\n")
            if _mem else "No company facts were found in memory for this task.\n\n"
        ) + (
            "GROUND IN REALITY: Do NOT invent concrete business-critical specifics - prices, "
            "tier structure, usage limits, budgets, dates, or real customer/contact data - and "
            "present them as fact. Use the known facts above where they exist. Where a needed "
            "product capability, integration, performance benefit or guarantee is not supplied, "
            "do not infer it from the product name or another company's profile. For a fictional "
            "exercise or unrelated brand, use only that exercise's supplied product facts. "
            "When the user prohibits additional claims, write neutral copy around the supplied "
            "facts; do not invent features or benefits to make it sound persuasive. Where a needed "
            "value is NOT known, either mark it as a clearly-labelled PROPOSED placeholder for the "
            "founder to confirm (e.g. 'Proposed - confirm: $X') OR raise it as an open question. "
            "NEVER call an invented value 'locked', 'source of truth', or 'final'. Proposing and "
            "flagging beats fabricating.\n\n"
        )

        from concurrent.futures import ThreadPoolExecutor, as_completed as _ac

        # Round 1 - opening positions + explicit asks at the seam (in parallel).
        def _round1(p):
            return _speak(p,
                f"{ground}Shared task: {task}\n\nOthers in the room: {_others_line(p)}\n\n"
                "Round 1 - state your INITIAL position on your part, and list the specific things "
                "you NEED FROM or want to AGREE WITH the other team at the handoff/seam (as direct "
                "questions to them). Flag any concrete value you don't actually know as a question "
                "for the founder rather than assuming it. 120-180 words.", 500)
        r1: dict[int, str] = {}
        with ThreadPoolExecutor(max_workers=min(len(participants), 4)) as pool:
            futs = {pool.submit(_round1, p): i for i, p in enumerate(participants)}
            for f in _ac(futs):
                r1[futs[f]] = f.result()
        for p in participants:
            self._orch(event="activity",
                       message=f"{_pname(p)} ({p['dept']}) shared their opening position.")

        transcript1 = "\n\n".join(
            f"[{_pname(participants[i])} - {participants[i]['dept']}]\n{t}"
            for i, t in sorted(r1.items()) if t)

        # Round 2 - answer each other, lock the seam, then DELIVER the real work.
        def _round2(p):
            return _speak(p,
                f"{ground}Shared task: {task}\n\nThe room's opening positions:\n{transcript1}\n\n"
                "Round 2 - do TWO things, in this order:\n"
                "1) Briefly answer the others' key questions and lock the shared seam decisions "
                "(handoff / criteria / definitions) in a few lines.\n"
                "2) Then DELIVER your FULL substantive part - the actual work product itself: the "
                "real content the user will use (e.g. the pricing tiers with names/prices/features, "
                "the copy and headlines, the campaign/plan). NOT just handoff rules, schemas, or "
                "governance - those are the small part; the deliverable is the point. Most of your "
                "answer must be the real deliverable content, built to align with the shared "
                "decisions; where you match another team's choice, name it. Follow GROUND IN "
                "REALITY: any concrete value you don't truly know is a 'Proposed - confirm' "
                "placeholder, NOT a locked fact. Be concrete and specific.", 1400)
        r2: dict[int, str] = {}
        with ThreadPoolExecutor(max_workers=min(len(participants), 4)) as pool:
            futs = {pool.submit(_round2, p): i for i, p in enumerate(participants)}
            for f in _ac(futs):
                r2[futs[f]] = f.result()
        for p in participants:
            self._orch(event="node_done", id=p["node_id"])

        outputs: dict[str, str] = {}
        silent: list[str] = []
        for i, p in enumerate(participants):
            txt = r2.get(i) or r1.get(i) or ""
            if txt:
                outputs[f"{_pname(p)} ({p['dept']})"] = txt
                if _job is not None:
                    _job.deliver(f"{_pname(p)} ({_prole(p)}, {p['dept']})", txt)
            else:
                silent.append(f"{_pname(p)} ({p['dept']})")

        # A missing team contribution cannot be represented as completed joint work.
        missing_outputs = [name for name in dict.fromkeys(p["dept"] for p in participants)
                           if not any(p["dept"] == name and (r2.get(i) or r1.get(i))
                                      for i, p in enumerate(participants))]
        if missing_outputs:
            return (
                {"error": "No response from departments: " + ", ".join(missing_outputs),
                 "silent_participants": silent},
                {"type": "error", "tool": "coordinate_departments"},
            )

        discussion = (transcript1 + "\n\n--- Round 2 (alignment) ---\n\n" + "\n\n".join(
            f"[{_pname(participants[i])} - {participants[i]['dept']}]\n{t}"
            for i, t in sorted(r2.items()) if t))[:6000]

        # 3. Synthesise the aligned specialist outputs into one cohesive deliverable.
        synthesis = self._synthesise_cross_dept(task, outputs, grounding=_mem)

        dept_names_final = list(dict.fromkeys(p["dept"] for p in participants))
        result: dict = {
            "task": task,
            "participants": [f"{_pname(p)} ({p['dept']})" for p in participants],
            "department_outputs": {k: v[:800] for k, v in outputs.items()},
            "discussion": discussion,
            "synthesis": synthesis,
            "status": "complete",
            "instruction": (
                "The specialists from each team have ALREADY met, discussed the seam, and "
                "aligned - the synthesised joint deliverable is above. This is the FINAL result. "
                "Present the synthesis to the user now. Do NOT call delegate_to_department, "
                "delegate_to_specialist, or coordinate_departments again - the work is DONE, "
                "calling them re-runs everything wastefully."
            ),
        }
        if created_names:
            result["session_id"] = session_id
            result["created_departments"] = created_names
            result["keep_prompt"] = (
                f"I dynamically created {len(created_names)} new department(s) for this task: "
                f"{', '.join(created_names)}. These are temporary. "
                "Ask the user if they want to keep them permanently."
            )

        _invalidate_snapshot(self.company_id)
        ret = (
            result,
            {
                "type": "cross_department_coordinated",
                "departments": dept_names_final,
                "participants": [f"{_pname(p)} ({p['dept']})" for p in participants],
                "created": created_names,
                "session_id": session_id if created_names else None,
                # carried so the reply/fallback can present it without re-running
                "deliverable": synthesis,
            },
        )
        # Cache so a duplicate call this request returns this instead of re-running.
        self._coordinate_result = ret
        return ret

    def _synthesise_cross_dept(self, task: str, outputs: dict[str, str], *, grounding: str = "") -> str:
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import GROQ_MODEL, GROQ_TEMPERATURE_CHAT, _use_primary_provider, _llm_call
        sections = "\n\n".join(
            f"=== {dept} ===\n{str(out)[:2000]}" for dept, out in outputs.items()
        )
        job = getattr(self, "_job", None)
        job_context = job.render(viewer="Alex") if job is not None else ""
        connected: list[str] = []
        try:
            from app.repositories.integration_repository import IntegrationRepository
            connected = sorted({str(r.get("provider") or "").replace("_", " ") for r in
                                IntegrationRepository().get_by_company(self.company_id) or []
                                if r.get("provider") and r.get("status") == "connected"})
        except Exception as e:  # noqa: BLE001
            log.debug(f"joint plan: connected tools not read: {e}")
        from datetime import date as _date
        # Today, so "next month" lands in the right year - the plan was dated 2024.
        company: dict = {}
        try:
            from app.repositories.company_repository import CompanyRepository
            company = CompanyRepository().find_one(id=self.company_id) or {}
        except Exception as e:  # noqa: BLE001
            log.debug(f"joint plan: company not read: {e}")
        # The company's own name and site, so a plan never signs off as "agentra.io".
        from datetime import timedelta as _timedelta
        _today = _date.today()
        _next = (_today.replace(day=1) + _timedelta(days=32)).replace(day=1)
        # Weekday and next month spelled out: a plan dated "Thursday Nov 21" (a Saturday) set
        # its deadlines a week before today for a launch "next month".
        tools_line = (f"TODAY: {_today.isoformat()} ({_today.strftime('%A')}); next month starts "
                      f"{_next.isoformat()}\n"
                      f"COMPANY: {company.get('name') or 'unknown'} - "
                      f"{company.get('website') or 'website not on file'}\n"
                      "CONNECTED TOOLS: " + (", ".join(connected) or "none yet"))
        try:
            resp = _llm_call(
                _use_primary_provider(),
                model=GROQ_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are Alex, Chief of Staff. Combine the team outputs below into "
                            "ONE cohesive, ready-to-use joint plan for the founder - this IS the "
                            "deliverable they'll read, so keep the real substance, don't shrink it to "
                            "a summary. Use clear sections per team, and a short 'How it fits together' "
                            "part covering the seams (handoff/criteria/timeline). Keep every concrete "
                            "detail (criteria, stages, numbers) - just remove duplication and resolve "
                            "any conflicts between the teams.\n"
                            "IMPORTANT - be honest about what's real vs assumed: keep any value the "
                            "teams marked 'Proposed'/'confirm' labelled as a proposal (do NOT upgrade "
                            "a guess to a stated fact), and if the teams had to assume business-"
                            "critical inputs the founder never gave (e.g. actual prices, tiers, "
                            "limits, budgets, real customer data), end with a short '⚠️ Needs your "
                            "input' list of exactly those items to confirm - so the founder knows "
                            "what to fill in before acting.\n"
                            "OUTPUT CONTRACT: The current original request in the JOB FILE overrides "
                            "the default plan format above and any earlier draft. Follow its requested "
                            "headings, audience, length and exact CTA. Copy exact required wording and "
                            "punctuation literally, including product names. If asked for just drafts, "
                            "return just those drafts, with no extra intro, alignment section, notes, "
                            "or offer to revise. Apply a word limit to each requested draft including "
                            "its subject/greeting/CTA. Do not add recipient placeholders to a generic "
                            "outreach draft when no recipient was requested. When a correction changes "
                            "the audience or CTA, replace the old value in every team's draft. "
                            "Do not assume specialist prose is evidence of product facts. Remove "
                            "capabilities, integrations, guarantees and performance benefits that "
                            "have no basis in the supplied facts, especially when the user says no "
                            "additional claims. For a fictional exercise, another company's profile "
                            "is not evidence. Neutral name/price/date/CTA copy is a complete draft "
                            "when those are the only facts supplied.\n"
                            + _JOINT_PLAN_RULES
                        ),
                    },
                    {
                        "role": "user",
                        "content": (f"{job_context}\n\n" if job_context else "")
                                   + f"{tools_line}\n\nTask: {task}\n\nDepartment outputs:\n{sections}",
                    },
                ],
                temperature=GROQ_TEMPERATURE_CHAT,
                max_tokens=4096,
            )
            draft = (resp.choices[0].message.content or "").strip()
            if not draft or job is None:
                return self._finish_joint_plan(draft, company, connected, task)
            # Team outputs are proposals, not independent evidence. A second pass reads
            # the founder's brief and source facts without the persuasive team pitches.
            # This catches invented capabilities that agreement between teams can amplify.
            earlier_requests = "\n".join(job.earlier_requests)
            checked = _llm_call(
                _use_primary_provider(), model=GROQ_MODEL, temperature=0, max_tokens=4096,
                messages=[
                    {"role": "system", "content": (
                        "Edit a proposed team deliverable against the founder's original brief. "
                        "Return JSON with unsupported_claims (a list of short unsupported claim "
                        "quotes from the draft) and corrected_deliverable (the full corrected text). "
                        "Identify unsupported claims BEFORE writing the corrected text. Preserve "
                        "requested headings, exact wording/punctuation, CTA and word limits. "
                        "Remove unrequested introductions, notes, variants and recipient placeholders. "
                        "The draft is NOT a factual source. Remove product capabilities, integrations, "
                        "performance benefits and guarantees not established in the founder's brief "
                        "or applicable known facts. Never infer a product's purpose from its name. "
                        "Company facts do not apply to an imaginary exercise product or another brand. "
                        "If only name, price and date were supplied, neutral copy announcing those "
                        "facts and the CTA is enough. Apply the latest correction over earlier "
                        "audiences and CTAs. Keep every remaining substantive, supported detail.\n"
                        "Also return unconnected_tools: the third-party software the corrected "
                        "text names that is not in CONNECTED TOOLS and that the founder did not "
                        "name - schedulers, email senders, CRMs, booking links, design or webinar "
                        "apps, NOT channels where the audience is (LinkedIn, X, Reddit, Product "
                        "Hunt, Instagram, YouTube) - as [{\"name\": exactly as written, \"kind\": "
                        "\"a social scheduler\"}], usually [].\n"
                        + _JOINT_PLAN_RULES
                    )},
                    {"role": "user", "content": (
                        f"{tools_line}\n\n"
                        f"CURRENT FOUNDER REQUEST:\n{job.request}\n\n"
                        f"EARLIER FOUNDER REQUESTS (background, current corrections win):\n{earlier_requests}\n\n"
                        f"KNOWN FACTS (only when applicable to this product):\n{grounding or '(none)'}\n\n"
                        f"PROPOSED DRAFT TO CHECK, NOT EVIDENCE:\n{draft}"
                    )},
                ],
            )
            raw = (checked.choices[0].message.content or "").strip()
            match = re.search(r"\{.*\}", raw, re.S)
            review = json.loads(match.group(0)) if match else {}
            corrected = review.get("corrected_deliverable")
            # Told to name only connected tools, plans still wrote "ready for Buffer/Hootsuite"
            # on an account with nothing connected; the review names them, code replaces them.
            tools = review.get("unconnected_tools") if isinstance(review, dict) else []
            return self._finish_joint_plan(
                corrected.strip() if isinstance(corrected, str) and corrected.strip() else draft,
                company, connected, task, tools if isinstance(tools, list) else [])
        except Exception as e:
            log.warning(f"_synthesise_cross_dept failed: {e}")
            return sections[:4000]

    @staticmethod
    def _finish_joint_plan(text: str, company: dict, connected: list[str], task: str,
                           tools: list | None = None) -> str:
        """What code holds every joint plan to, after the model has written and checked it."""
        text = _weekdays_fixed(_feedback_not_votes(_drop_vote_incentives(text)))
        text = _named_as_kinds(text, tools or [], connected, task)
        text = _catalog_tools_marked(text, connected, task)
        return _own_site_fixed(text, company.get("website") or "")

    def _select_specialists(self, task: str, dept_name: str, roster: list[dict]) -> list[dict]:
        """Let the LLM pick exactly the specialists this task genuinely needs from the
        team - however many that is (a focused seam may need 1, a broad task a few).
        No fixed count: the model decides based on the work, not a hard cap. Falls back
        to the first couple of members only if the pick fails."""
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import GROQ_MODEL, _use_primary_provider, _llm_call
        specialists = [n for n in roster if "director" not in (n.get("role") or "").lower()]
        pool = specialists or roster
        if len(pool) <= 1:
            return pool[:1]
        listing = "\n".join(
            f"- {n.get('name')} | role: {(n.get('role') or '').replace('_', ' ')} "
            f"| {str(n.get('field') or n.get('system_prompt') or '')[:120]}"
            for n in pool
        )
        try:
            resp = _llm_call(
                _use_primary_provider(),
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": (
                        "Pick the team members whose expertise THIS task genuinely needs for the "
                        "cross-team seam (the handoff / shared decisions with the other team). "
                        "Choose exactly as many as the work requires and NO more - often just 1, "
                        "sometimes a few for a broad task. Do not pad the list to hit a number, "
                        "and do not include people whose skills the task doesn't touch. Return "
                        "ONLY a JSON array of their exact names - nothing else."
                    )},
                    {"role": "user",
                     "content": f"Team: {dept_name}\nTask: {task}\n\nMembers:\n{listing}"},
                ],
                temperature=0,
                max_tokens=100,
            )
            raw = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\[.*\]", raw, re.S)
            names = json.loads(m.group(0)) if m else []
            by_name = {(n.get("name") or "").strip().lower(): n for n in pool}
            picked = [by_name[x.strip().lower()] for x in names
                      if isinstance(x, str) and x.strip().lower() in by_name]
            # Safety bound only - keeps a runaway pick from pulling the whole dept
            # (which would defeat the lightweight, focused-collaboration purpose).
            picked = picked[:4]
            if picked:
                log.info(f"collaborate[{dept_name}] picked {len(picked)}: {[n.get('name') for n in picked]}")
                return picked
        except Exception as e:
            log.warning(f"_select_specialists failed: {e}")
        return pool[:2]

    def _missing_input_gate(self, task: str, convo: str = "") -> tuple[str, list[str], dict]:
        """Ask-first gate for ANY work-producing route (coordinate / delegate /
        propose_workflow). If doing this task well needs specific facts/details/
        decisions the agent does NOT have (not in company memory, not stated in the
        recent conversation), return (question, options) asking the user - so the team
        never fabricates the user's own facts. options is 3-4 tappable choices when
        the ask is a clear choice, else []. Returns ('', []) to proceed. LLM judgement,
        not a keyword rule."""
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import GROQ_MODEL, _llm_call_resilient
        profile = self._company_profile_facts()
        grounding = self._task_grounding(task)
        # WHAT IS ACTUALLY CONNECTED, because a question can be fabricated too.
        #
        # Measured: asked to set up a campaign, this gate produced a tidy four-field form
        # whose channel question offered LinkedIn Sponsored Content and Facebook/Instagram
        # Ads. Neither is connected; only Google Ads is. A founder picking LinkedIn there
        # has made a decision that cannot be carried out, and will find that out later,
        # after they thought this was settled. Offering a capability we do not have is the
        # same failure as inventing a number - it just looks like a helpful question.
        # WHAT WE CAN FIND OUT WITHOUT ASKING. The gate decides what to ask for while
        # knowing the company profile, the memory and the conversation - and nothing at
        # all about what this team can do. So it asks for whatever the task mentions,
        # including the things a tool was built to work out.
        #
        # Measured, and it is the most expensive version of this failure: "set up a coffee
        # meet with <person> next week" was answered with a form demanding the exact date,
        # the exact time and the location. propose_meeting exists to READ THE CALENDAR,
        # find when this company is actually free, and offer those times to the other
        # person - the founder is not supposed to know any of it. Not one tool ran. Called
        # directly with no date at all, the same tool found slots and sent the mail.
        #
        # This is a fact, not another instruction. Telling a model "do not ask for things
        # you can find out" competes with what the task text is asking for; showing it the
        # tools does not.
        capabilities = ""
        try:
            lines = []
            for t in (self._get_tools() or []):
                fn = t.get("function") or {}
                name = fn.get("name") or ""
                desc = (fn.get("description") or "").strip().replace("\n", " ")
                if name:
                    lines.append(f"- {name}: {desc[:110]}")
            if lines:
                capabilities = (
                    "WHAT THIS TEAM CAN ALREADY DO (these run AFTER this gate - anything "
                    "they work out is the team's, never a field):\n"
                    + "\n".join(lines[:40]) + "\n\n")
        except Exception as e:
            log.debug(f"input-gate: capability list unavailable: {e}")

        connected: list[str] = []
        try:
            from app.repositories.integration_repository import IntegrationRepository

            for row in (IntegrationRepository().get_by_company(self.company_id) or []):
                name = (row.get("provider") or "").strip()
                if name and (row.get("status") or "connected") != "disconnected":
                    connected.append(name.replace("_", " "))
        except Exception as e:
            log.debug(f"input-gate: connected list unavailable: {e}")
        known = (
            (f"COMPANY PROFILE (the founder filled this in at setup - it is ALREADY THEIRS, "
             f"treat it as given):\n{profile}\n\n"
             if profile else "COMPANY PROFILE: (empty - nothing was captured at setup)\n\n")
            + (f"COMPANY MEMORY:\n{grounding}\n\n" if grounding else "COMPANY MEMORY: (nothing relevant found)\n\n")
            + capabilities
            + (f"CONNECTED SYSTEMS (the only places this company can actually run or read "
               f"anything - everything else would have to be connected first):\n"
               f"{', '.join(sorted(set(connected)))}\n\n" if connected else
               "CONNECTED SYSTEMS: (nothing is connected yet)\n\n")
            + (f"RECENT CONVERSATION (the user may have just given the info here):\n{convo}\n" if convo else "")
        )
        try:
            resp = _llm_call_resilient(
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": (
                        "You are Alex, deciding whether to ASK the founder BEFORE the team starts - "
                        "and if you ask, gathering EVERYTHING you need in ONE message, never one "
                        "question at a time.\n"
                        "CORE RULE: the team must NOT invent the founder's OWN facts or decisions. If "
                        "doing this task well needs specifics only the founder can provide - and they "
                        "are NOT already in the company memory or the recent conversation - ask for "
                        "them first. Founder-owned inputs = real product/feature facts, pricing the "
                        "founder set, budget/comp, target audience/markets, names, dates, brand/legal "
                        "constraints, headcount.\n"
                        "NEVER ASK ABOUT CRAFT: HOW the work gets executed is the TEAM's job, not the "
                        "founder's. Do NOT ask about search strings, boolean queries, candidate "
                        "filters, sourcing-channel tactics, tool settings, formatting, wording, or "
                        "any 'which exact option' the team can decide from its own expertise. Asking "
                        "the founder to pick a LinkedIn boolean string, a filter, or a company-size "
                        "range is WRONG - the recruiter decides that and just does it. SCOPE is craft "
                        "too: how far back research reaches, how many sources, how long a document "
                        "runs, which sections it has. When the only things 'missing' are craft, "
                        "PROCEED and ask nothing.\n"
                        "NOTHING TO ASK ABOUT SOMEONE ELSE: when the task is research into an "
                        "EXTERNAL subject - another company, a market, a published claim - the "
                        "founder owns none of those facts and cannot supply them; gathering them IS "
                        "the work. Proceed. In particular such research has no reporting window to "
                        "choose: a competitor dossier or market study covers what the evidence "
                        "supports. A time window belongs only to OUR OWN measured numbers over a "
                        "period, and even then it is the analyst's default unless the founder cares.\n"
                        "BATCH, DON'T DRIP: if you genuinely need founder input, put ALL of it in ONE "
                        "question - list every missing item together so they answer once and the team "
                        "then runs. Never surface one item now and hold the rest for later turns; "
                        "that death-by-a-thousand-questions is exactly what to avoid.\n"
                        "NEVER RE-ASK WHAT YOU ALREADY HAVE: COMPANY PROFILE, COMPANY MEMORY and "
                        "RECENT CONVERSATION below are all things the founder ALREADY gave us. "
                        "Anything present in ANY of them is ANSWERED - never ask for it again, in "
                        "any wording. Making the founder re-type their own product description, "
                        "audience, markets, competitors or goals reads as if the product forgot "
                        "them, and is the worst mistake you can make here. Ask ONLY for what is "
                        "genuinely absent from all three. If the founder says 'you already have my "
                        "details / check my company', that means you failed to read the profile: "
                        "read it and proceed.\n"
                        "ALREADY-ANSWERED / GO: if the founder already gave the info in the "
                        "conversation, or told you to proceed ('run', 'go', 'start', 'do it', "
                        "'whatever you think'), do NOT ask - proceed.\n"
                        "OPTIONS - for the single most decision-like item, give 3-4 concrete tappable "
                        "answers in \"options\" (still list any other needed items in the question "
                        "text). Use \"options\": [] when the primary need is genuinely free-form (a "
                        "specific number/name/text). NEVER add an 'Other' option yourself - the UI "
                        "adds that.\n"
                        "FIELDS - ask for them as a FORM, not as a paragraph of questions. One entry "
                        "in \"fields\" per thing you need, each: key (short_snake_case), label (what "
                        "you would call it out loud), type ('choice' with 3-4 options when it is a "
                        "decision between known alternatives, 'number' for a figure, otherwise "
                        "'text'), and required (true only when the work genuinely cannot start "
                        "without it). Keep it to FOUR at the very most - a long form is the same "
                        "wall of questions with boxes drawn round it, and every field you can answer "
                        "from what you were given above is one the founder should never see.\n"
                        "NEVER OFFER WHAT IS NOT CONNECTED. Every option you put in front of "
                        "them must be something this company can actually do today, from the "
                        "connected systems above. If only one channel is connected, that is not a "
                        "choice to be offered - it is a line for \"known\". Asking them to pick "
                        "between things we cannot run wastes a real decision and they find out "
                        "afterwards.\n"
                        "MARK WHO EACH FIELD BELONGS TO with \"owner\". It is \"founder\" "
                        "when the answer is genuinely theirs to give: money they will commit, a "
                        "direction only they can choose between, a fact about their business "
                        "that lives nowhere else. It is \"team\" when a competent colleague "
                        "would simply decide it and get on with the work - anything you would "
                        "not interrupt someone to ask. Money is always \"founder\": never infer "
                        "an amount from what a company like theirs might spend.\n"
                        "Mark honestly rather than defensively. A \"team\" field is removed "
                        "before the founder ever sees it, so marking everything \"founder\" to "
                        "be safe rebuilds the wall of questions this exists to replace.\n"
                        "MONEY: mark the field \"unit\": \"money\" and write NO currency in the "
                        "label - not a code, not a symbol, not 'in dollars'. You do not know what "
                        "this account bills in and the system does; it fills the currency in "
                        "after you. A currency you guessed becomes the one they answer in.\n"
                        "KNOWN - list in \"known\" the things you needed and ALREADY have, one short "
                        "'Label: value' line each, taken only from the profile, memory or "
                        "conversation above. This is shown to the founder so they can see what you "
                        "are proceeding with. Never invent a line here: if it is not in what you "
                        "were given, it is not known, it is a field.\n"
                        "FINAL GO/ASK BAR: ask only when a founder-owned input blocks ANY honest, "
                        "useful work right now. A plan, strategy, research brief, draft, organic "
                        "content piece, or creative concept can proceed from the company context "
                        "and the team's judgement; unknown budget or targets stay explicitly TBD/"
                        "unconfirmed and must never be invented. A broad desired outcome or a "
                        "negative company condition is already a valid brief - deciding the first "
                        "useful deliverable is the team's job. If the founder delegates judgement "
                        "('you decide', 'whatever you think'), proceed and choose a no-spend, "
                        "reversible first action when money or external publishing was not approved. "
                        "Ask only before an irreversible send/publish/spend, or when no meaningful "
                        "draft or analysis can be produced without the missing fact.\n"
                        "Return ONLY JSON: {\"ask\": true|false, \"question\": \"...\", "
                        "\"options\": [\"...\"], \"fields\": [{\"key\": \"...\", \"label\": \"...\", "
                        "\"type\": \"text|choice|number\", "
                        "\"unit\": \"money\" (money fields only), "
                        "\"owner\": \"founder|team\", "
                        "\"options\": [\"...\"], \"required\": true}], "
                        "\"known\": [\"Label: value\"]}."
                    )},
                    {"role": "user", "content": f"Task: {task}\n\n{known}"},
                ],
                temperature=0,
                max_tokens=300,
            )
            raw = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\{.*\}", raw, re.S)
            data = json.loads(m.group(0)) if m else {}
            if data.get("ask") and str(data.get("question") or "").strip():
                q = str(data["question"]).strip()
                opts = [str(o).strip() for o in (data.get("options") or [])
                        if str(o).strip()][:4]
                form = _gate_form(data)
                self._price_the_form(form)
                log.info(f"input-gate: ASK ({len(opts)} opts, "
                         f"{len(form.get('fields') or [])} fields) -> {q[:70]}")
                return q, opts, form
        except Exception as e:
            log.warning(f"_missing_input_gate failed: {e}")
        return "", [], {}

    def _price_the_form(self, form: dict) -> None:
        """Put the ad account's OWN currency on every money field, in place.

        Deterministic on purpose. Three different promptings of the gate were measured and
        every one of them labelled the budget "(USD)" for an account that bills in INR -
        including the one that was handed the founder's timezone and told not to guess. The
        model has a prior about money and an instruction does not outweigh it, so the model
        is asked only what KIND of field this is, and the currency comes from the account.

        Silent when there is no money field, and silent when the account cannot be reached:
        an unlabelled figure is answered in the founder's own currency, which is the right
        answer anyway. Only a WRONG label is worse than none.
        """
        money = [f for f in (form.get("fields") or []) if f.get("unit") == "money"]
        if not money:
            return
        try:
            from app.core.async_bridge import run_async
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService

            code = run_async(GoogleAdsApiService().account_currency(self.company_id))
        except Exception as e:
            log.debug(f"input-gate: account currency unavailable: {e}")
            return
        if not code:
            return
        shown = _CURRENCY_SYMBOL.get(code, code)
        for f in money:
            f["label"] = f"{f['label']} ({shown})"
        log.info(f"input-gate: priced {len(money)} money field(s) in {code}")

    def _accept_dynamic_team(self, args: dict) -> tuple[dict, dict]:
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import _invalidate_snapshot
        from app.services.company.ephemeral_agent_service import EphemeralAgentService
        session_id = (args.get("session_id") or "").strip()
        if not session_id:
            return (
                {"error": "session_id is required"},
                {"type": "error", "tool": "accept_dynamic_team"},
            )
        EphemeralAgentService().promote_session(self.company_id, session_id)
        _invalidate_snapshot(self.company_id)
        log.info(f"Dynamic team promoted: session={session_id[:8]}")
        return (
            {"promoted": True, "session_id": session_id,
             "message": "The new departments and agents are now permanent members of your organisation."},
            {"type": "dynamic_team_accepted", "session_id": session_id},
        )

    def _discard_dynamic_team(self, args: dict) -> tuple[dict, dict]:
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import _invalidate_snapshot
        from app.services.company.ephemeral_agent_service import EphemeralAgentService
        session_id = (args.get("session_id") or "").strip()
        if not session_id:
            return (
                {"error": "session_id is required"},
                {"type": "error", "tool": "discard_dynamic_team"},
            )
        EphemeralAgentService().discard_session(self.company_id, session_id)
        _invalidate_snapshot(self.company_id)
        log.info(f"Dynamic team discarded: session={session_id[:8]}")
        return (
            {"discarded": True, "session_id": session_id,
             "message": "The temporary departments have been removed."},
            {"type": "dynamic_team_discarded", "session_id": session_id},
        )

    @staticmethod
    def _installed_match(name: str, installed: list) -> bool:
        """Is the team being called missing actually on the list of installed teams?

        Asked because the answer was already in hand and got contradicted anyway: the
        model was handed "Installed teams: Marketing" and told the founder they had no
        Marketing department. Matched the same two ways the department lookup matches -
        exactly, then by containment - so "Marketing" finds "Marketing" and "marketing
        team" finds it too.
        """
        want = (name or "").strip().lower()
        if not want:
            return False
        names = [str(n or "").strip().lower() for n in (installed or []) if n]
        return any(want == n or want in n or n in want for n in names)

    def _find_dept_by_name(self, name: str) -> dict | None:
        # No name → don't match anything (the department is inferred from the task
        # later). Guard required because "" in any_string is always True, which
        # would otherwise mis-match the first department in the list.
        if not name.strip():
            return None
        depts = self._departments.get_by_company(self.company_id)
        lower = name.lower()
        for d in depts:
            if d.get("name", "").lower() == lower:
                return d
        for d in depts:
            if lower in d.get("name", "").lower():
                return d
        # The user/Alex often names the AGENT or its title ("Database Architect")
        # rather than the team it lives in ("Product Development"). Resolve via the
        # agents so a follow-up continues with the existing (incl. just-created
        # ephemeral) team instead of proposing a duplicate.
        return self._find_dept_by_agent_name(name, depts)

    def _route_task_to_installed_dept(self, task: str) -> dict | None:
        """When a delegate names no team (or one that doesn't resolve), pick the
        BEST-FIT team the company ALREADY has - so a marketing task goes to the
        installed Marketing team instead of spinning up a duplicate temporary one.

        One small LLM classification (intent, not keywords) over the real installed
        teams + their rosters. Returns an existing department dict, or None when the
        task genuinely belongs to a domain no current team covers (then the caller
        creates the team as before). Memoized per task."""
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import GROQ_MODEL, _use_primary_provider, _llm_call
        task = (task or "").strip()
        if not task:
            return None

        depts = self._departments.get_by_company(self.company_id) or []
        # Real, installed teams only - never route work into a leftover temporary one.
        depts = [d for d in depts if d.get("name") and not d.get("is_temporary")]
        if not depts:
            return None

        key = task.lower()[:1500]
        if key in self._dept_route_memo:
            name = self._dept_route_memo[key]
            return next((d for d in depts if d.get("name") == name), None) if name else None

        # Roster per team so the model routes on what each team can actually do.
        try:
            emps = self._dept_employees.get_all_active_by_company(self.company_id) or []
        except Exception:
            emps = []
        roles_by_dept: dict[str, list[str]] = {}
        for e in emps:
            label = (e.get("field") or (e.get("role") or "").replace("_", " ")).strip()
            if label:
                roles_by_dept.setdefault(e.get("department_id"), []).append(label)
        roster = "\n".join(
            f"- {d['name']}"
            + (f" (does: {', '.join(roles_by_dept.get(d['id'], [])[:8])})"
               if roles_by_dept.get(d["id"]) else "")
            for d in depts
        )

        system = (
            "You route a work request to the team that should own it, choosing ONLY "
            "from the company's existing teams below. Judge by what each team actually "
            "does (its roster), not by surface keywords - a social-media / blog / SEO / "
            "campaign task belongs to a Marketing team even if it never says 'marketing'.\n\n"
            f"Existing teams:\n{roster}\n\n"
            "Reply with ONLY the EXACT team name that should own this task. If NO existing "
            "team plausibly covers it (it needs a genuinely different function - e.g. Legal, "
            "Finance, Engineering - that isn't listed), reply with exactly NONE."
        )
        try:
            _kwargs = dict(
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": task[:1000]}],
                temperature=0,
                max_tokens=24,
            )
            try:
                # Same reasoning as integrations.py - see _llm_call_resilient.
                resp = _llm_call_resilient(model=GROQ_MODEL, **_kwargs)
            except Exception:
                resp = _llm_call(_use_primary_provider(), model=GROQ_MODEL, grok_fast=True, **_kwargs)
            answer = (resp.choices[0].message.content or "").strip().strip('"').strip()
        except Exception as e:
            # NOT MEMOIZED. This is one LLM call and it fails when providers are
            # degraded; writing that down as "no team covers this" makes an outage
            # permanent for the task text that hit it. A cache holds answers, not
            # accidents.
            log.warning(f"_route_task_to_installed_dept failed: {e}")
            # AND ONE TEAM MEANS ONE ANSWER. Returning None here tells the caller no
            # existing team covers the work, and the founder is offered a department
            # they already have - which is what happened: sixteen marketing agents on
            # the roster and an offer to install Marketing. With a single team the task
            # belongs to it or to nobody, and proposing a second one is never the move.
            if len(depts) == 1:
                log.info(f"routing call failed - the company has one team "
                         f"('{depts[0].get('name')}'), so the work goes there")
                return depts[0]
            return None

        if not answer or answer.upper() == "NONE":
            self._dept_route_memo[key] = None
            return None
        # Match the model's answer back to a real team (exact, then overlap).
        al = answer.lower()
        match = next((d for d in depts if d["name"].lower() == al), None)
        if not match and len(al) >= 4:
            match = next(
                (d for d in depts
                 if al in d["name"].lower() or d["name"].lower() in al),
                None,
            )
        self._dept_route_memo[key] = match["name"] if match else None
        return match

    def _find_dept_by_agent_name(self, name: str, depts: list | None = None) -> dict | None:
        """Find the department that owns an agent matching `name` by name/role/field.

        Intentionally conservative: a follow-up that names the *same* agent/title
        should resolve to its team, but an UNRELATED request ('video editor' when
        only a 'Database Architect' exists) must NOT match - otherwise the new work
        gets misrouted instead of spawning the right specialist."""
        needle = (name or "").strip().lower()
        if len(needle) < 3:
            return None
        if depts is None:
            depts = self._departments.get_by_company(self.company_id)
        by_id = {d["id"]: d for d in depts if d.get("id")}
        if not by_id:
            return None
        try:
            agents = self._dept_employees.get_all_active_by_company(self.company_id)
        except Exception as e:
            log.warning(f"_find_dept_by_agent_name lookup failed: {e}")
            return None

        def exact_ids(a: dict) -> set[str]:
            # Any identifier may match the requested name exactly.
            return {f for f in (
                (a.get("name") or "").lower(),
                (a.get("role") or "").replace("_", " ").lower(),
                (a.get("field") or "").lower(),
            ) if f}

        def desc_ids(a: dict) -> list[str]:
            # Descriptive title/role only (NOT the bare first name) for fuzzy match,
            # and only tokens long enough that a substring hit is meaningful - a
            # short first name like 'Eli' must never substring-match 'reliable'.
            return [f for f in (
                (a.get("role") or "").replace("_", " ").lower(),
                (a.get("field") or "").lower(),
            ) if len(f) >= 4]

        # 1. Exact match on any identifier (name / role / field).
        for a in agents:
            if needle in exact_ids(a):
                return by_id.get(a.get("department_id"))
        # 2. Fuzzy match on the descriptive title/role only, both directions.
        for a in agents:
            if any(needle in f or f in needle for f in desc_ids(a)):
                return by_id.get(a.get("department_id"))
        return None
