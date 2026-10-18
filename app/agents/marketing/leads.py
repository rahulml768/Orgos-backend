"""Sending work to a team's lead instead of to one person on the team.

Alex and the director pick WHO does a piece of work, and they pick one person: "a LinkedIn post"
became Blake, "a keyword brief" became the research analyst. The people under a lead are not
who the lead is for - a lead reads the request, decides which of its people it needs, and
hands each their part. So when the one picked is a general member of a team that has a lead
in this workspace, the work goes to the lead.

Only the general roles are redirected. Someone asked for BY their channel or their craft -
the LinkedIn specialist, the designer, the deck-maker - is asked, because naming them already
did the lead's job.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: The roles that stand for "someone on that team", picked by default when the request is
#: about the whole discipline rather than one channel or craft. The research analyst is here
#: because "a keyword brief" is picked for research as often as for SEO.
GENERAL_ROLES = frozenset({"social_media_manager", "seo_specialist", "content_writer"})
REDIRECTABLE = GENERAL_ROLES | {"research_analyst"}

#: team named by the classification below -> the lead role that runs it.
TEAM_LEAD = {"social": "social_lead", "seo": "seo_lead", "content": "content_lead"}


def team_of_request(task: str) -> str:
    """Whose work a request is: "social", "seo", "content", or "" for anyone else.

    A named choice that code branches on, not a keyword list: the picker (Alex, the director)
    chooses one person from a long roster and chooses by role names, so "LinkedIn and X posts"
    went to the content writer and "a keyword brief plus a technical check" to the research
    analyst. Asking for the team directly, as the only question, gets it right where the
    picking did not.
    """
    if not (task or "").strip():
        return ""
    try:
        from app.agents.intent_router import IntentRouter
        data = IntentRouter._llm_json(
            "Which marketing team does this request belong to?\n"
            "- social: posts, replies or a calendar for the company's own LinkedIn, X, "
            "Instagram or Reddit.\n"
            "- seo: organic search - how a site is crawled and read, keywords, which article "
            "to write for search, rankings, links, being cited by AI answer engines.\n"
            "- content: writing that is not a social post - articles, blog posts, case "
            "studies, ad copy, email sequences.\n"
            "- other: anything else (research on rivals or markets, analytics, paid campaigns, "
            "landing pages, decks, images...).\n"
            "A request that needs more than one team belongs to the one that does most of the "
            "work.\n\nREQUEST:\n" + task[:1200] +
            '\n\nReturn JSON: {"team": "social|seo|content|other"}', max_tokens=40)
    except Exception:
        return ""
    team = str((data or {}).get("team") or "").strip().lower()
    return team if team in TEAM_LEAD else ""


def lead_for(chosen: dict | None, nodes: list[dict], task: str = "") -> dict | None:
    """The lead this member's work should go to, or None to ask the member directly."""
    from app.services.departments.mission import LEAD_ROLES

    role = str((chosen or {}).get("role") or "").lower()
    if not chosen or role not in REDIRECTABLE:
        return None
    leads = {str(n.get("role") or "").lower(): n for n in nodes or []
             if str(n.get("role") or "").lower() in LEAD_ROLES and n.get("is_active", True)}
    if not leads:
        return None
    team = team_of_request(task)
    if team and TEAM_LEAD[team] in leads:
        return leads[TEAM_LEAD[team]]
    if role not in GENERAL_ROLES:
        return None
    parent = chosen.get("parent_id")
    return next((n for n in leads.values() if n.get("id") == parent), None)


class SeesPeerLeads:
    """A lead that can see the other leads, so it can hand them what is not its team's.

    A lead is shown its own people and decides among them. Asked for LinkedIn and X posts,
    the content lead gave them to the content writer - the one person on its list who
    writes short copy - and the social team, which exists for exactly that, was not on the
    list. (A brief that named the social lead did not change it: the roster is what a model
    chooses from.) Delegation finds anyone in the department by name, so showing the peers is
    all it takes.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if getattr(self, "_children", None):
            self._peers = self._peer_leads()
            self._children = list(self._children) + self._peers

    def _peer_leads(self) -> list[dict]:
        """The other active leads in this department that are not already on my list."""
        from app.services.departments.mission import LEAD_ROLES
        try:
            everyone = self._agents.get_by_department(self.node.get("department_id")) or []
        except Exception:
            return []
        mine = {c.get("id") for c in self._children}
        return [n for n in everyone
                if str(n.get("role") or "").lower() in LEAD_ROLES
                and n.get("id") != self.node.get("id") and n.get("id") not in mine
                and str(n.get("role") or "").lower() != str(self.node.get("role") or "").lower()
                and n.get("is_active", True)]


class ChoosesWhoItNeeds:
    """A lead decides who its request needs as a question of its own, before it delegates.

    Left to delegate in the same breath as reading the request, the SEO lead gave "is our site
    ready to be cited by ChatGPT and Google AI Overviews?" to technical SEO and keyword SEO,
    three times in a row, with the GEO specialist - whose whole job that is - on its list and
    named for exactly that in its brief. Asked only "which of these does the request need,
    going by what each owns?", the same model answers it; the answer is then put in front of
    the delegation so it is followed, not rediscovered.
    """

    def run(self, task: str, context: str = ""):
        needed = self._who_this_needs(task)
        # Roles, remembered for the gate in _delegate below: telling the model "delegate to
        # no one else" did not hold (it gave the GEO question to technical SEO and to the
        # rankings specialist after being told, in writing, to give it to GEO), so the
        # choice is enforced where the delegation happens.
        self._needed_roles = [r for r in (n.rsplit("(", 1)[-1].rstrip(")") for n in needed) if r]
        if needed:
            log.info(f"[{self.node.get('role')}] this request needs: {', '.join(needed)}")
            task = (f"{task}\n\nWHO THIS NEEDS - decided from what each person owns: "
                    f"{', '.join(needed)}. Give each of them their part with delegate_to, one "
                    "delegation each, and delegate to no one else.")
        result = super().run(task, context)
        return self._hand_back_their_work(result)

    @staticmethod
    def _hand_back_their_work(result):
        """The lead's answer IS what its people made, under their names - not the lead's account.

        Asked whether the site was ready to be cited by ChatGPT, the SEO lead delegated to the
        GEO and technical specialists and then wrote its own summary instead of theirs:
        "Yes, our website is ready... because the early-access launch signal shows..." - a
        verdict nobody had reached, which Alex then passed to the founder as the answer. The
        brief said to hand back their work in full; a model's summary of work is the thing it
        embellishes, so the work itself is put in its place.
        """
        if not isinstance(result, dict):
            return result
        parts = []
        for d in result.get("delegations") or []:
            text = str((d or {}).get("output") or "").strip()
            if text:
                who = (d.get("name") or str(d.get("to") or "").replace("_", " ")).strip()
                parts.append(f"## From {who}\n\n{text}")
        if parts:
            result = {**result, "output": "\n\n".join(parts)}
        return result

    def _delegate(self, args: dict, delegations: list):
        wanted = getattr(self, "_needed_roles", None)
        if wanted:
            child = self._agents.find_in_department(self.node.get("department_id"),
                                                    args.get("target") or "")
            role = str((child or {}).get("role") or "").lower()
            # Only my own people are held to the choice: work for someone outside my team (the
            # writer an SEO brief goes to) is not the choice's to refuse.
            if role and role not in wanted and (child or {}).get("parent_id") == self.node.get("id"):
                return ({"error": (f"{role} is not needed for this request. Delegate to: "
                                   f"{', '.join(wanted)}.")},
                        {"type": "error", "tool": "delegate_to", "message": "not needed"})
        return super()._delegate(args, delegations)

    def _own_people(self) -> list[dict]:
        """My own reports: the people on my list that are not another team's lead."""
        peers = {p.get("id") for p in self._peer_leads_cached()}
        return [c for c in getattr(self, "_children", None) or [] if c.get("id") not in peers]

    def _peer_leads_cached(self) -> list[dict]:
        return getattr(self, "_peers", None) or []

    def _who_this_needs(self, task: str) -> list[str]:
        people = [c for c in getattr(self, "_children", None) or [] if c.get("role")]
        if not people or not (task or "").strip():
            return []
        try:
            from app.agents.intent_router import IntentRouter
            from app.agents.intent_router import ROLE_CATALOG
            from app.services.departments.mission import _remit
            mine = {n.get("id") for n in self._own_people()}
            # What each one owns, in their own words: a field alone ("GEO - AI search
            # citations") was not enough for the model to connect "cited by ChatGPT" to the
            # person whose whole job it is - it chose rankings and technical SEO five times
            # in six. The people of other teams are marked, so they are chosen only for work
            # that is theirs.
            listed = "\n".join(
                f"- {c['role']}: {c.get('name') or ''} - "
                f"{c.get('field') + '. ' if c.get('field') else ''}"
                f"{ROLE_CATALOG.get(str(c['role']).lower()) or _remit(c.get('system_prompt'), str(c['role']))}"
                f"{'' if c.get('id') in mine else ' (another team)'}"
                for c in people)
            data = IntentRouter._llm_json(
                "Which of these people does this request need? Judge only by what each one "
                f"owns.\n{listed}\n\nChoose the ones whose remit the request falls in - "
                "usually one or two, and only those. Someone from another team only if the "
                "request needs work that is theirs.\n\n"
                f"REQUEST:\n{task[:1500]}\n\n"
                'Return JSON: {"roles": ["role", ...]}', max_tokens=80)
            picked = (data or {}).get("roles")
        except Exception:
            return []
        known = {str(c["role"]).lower(): c for c in people}
        roles = [str(r).strip().lower() for r in picked] if isinstance(picked, list) else []
        roles = [r for i, r in enumerate(roles) if r in known and r not in roles[:i]]
        return [f"{known[r].get('name') or r} ({r})" for r in roles]
