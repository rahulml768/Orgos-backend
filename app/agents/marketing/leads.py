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
            "to write for search, rankings, links.\n"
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
            self._children = list(self._children) + self._peer_leads()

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
                and n.get("is_active", True)]
