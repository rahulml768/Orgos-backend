"""Marketing in modules: install the parts a company needs, add the rest when it wants them.

Marketing is twenty-seven people, and a new company that has never posted anywhere does not
need a Reddit specialist. The department is installed as a core team plus the modules the
owner picks, and the rest can be added later without touching what is there.

The map is code, not data: a role belongs to a module, and the module is what an owner is
asked about. A role this map does not know belongs to core, so a person added to the catalog
later is installed rather than silently left out. The leads need nothing special: the graph
wires a team under its lead when the lead is there and under the director when it is not
(services/marketing_graph.py), and the director plans whoever is installed.
"""

from __future__ import annotations

#: Roles that are no longer installed. The content, SEO and social leads stood between the
#: director and the people who do the work and only passed it on: one more model call per piece
#: of work, one more place for it to drift, and three more names a founder had to understand.
#: The director hands work to the specialists directly (the graph already wires a team under
#: the director when its lead is absent). Kept here, not deleted from the catalog, so an older
#: workspace that still has them can be recognised and moved over (migration 140).
#:
#: Technical SEO (Tess) and keyword SEO (Kit) were slices of Reese's own machinery with her tools
#: cut down (agents/marketing/scoped.py): three people for one discipline, and a request that
#: needed both halves was split in two and handed back as two answers. Reese does SEO whole
#: again (migration 141); GEO stays its own person, because being cited by AI answer engines
#: is a different outcome from ranking.
#:
#: The same for writing and social: Wren (long-form) and Cody (conversion copy) were slices of
#: Blake, and Lena, Theo and Ivy (LinkedIn, X, Instagram) slices of Quinn - Blake writes and
#: Quinn runs every channel again (migration 142). Avery's key-account work is Elliot's now:
#: for a young company, existing customers are reached by email.
RETIRED: frozenset[str] = frozenset({
    "content_lead", "seo_lead", "social_lead",
    "technical_seo_specialist", "keyword_seo_specialist",
    "longform_writer", "copywriter",
    "linkedin_specialist", "twitter_specialist", "instagram_specialist",
    "account_manager",
})

#: Roles that are another person's skill, not a person of their own: role -> the role whose
#: name and face it works under. They keep their own machinery - Piper's deck pipeline, Kai's
#: and Logan's ad platforms, Sage's landing pages, Skylar's voice guide - because folding that
#: into one class would collide (two ad platforms share every tool name) or lose a pipeline
#: that runs after the loop. What changes is who the founder meets: Jordan makes images and
#: decks, Parker runs ads and landing pages, Sterling owns brand strategy and voice. Their rows
#: carry the host's name (migration 143), and every list a founder sees shows the host only.
ABSORBED: dict[str, str] = {
    "brand_voice_specialist": "brand_strategist",
    "presentation_specialist": "creative_designer",
    "meta_ads_manager": "campaign_manager",
    "google_ads_manager": "campaign_manager",
    "demand_gen_specialist": "campaign_manager",
}


#: The names those skills had as people. Prompts written before the merge still hand work to
#: "Sage" or "Kai"; the name now means the role, so the work still lands.
FORMER_NAMES: dict[str, str] = {
    "skylar": "brand_voice_specialist", "piper": "presentation_specialist",
    "kai": "meta_ads_manager", "logan": "google_ads_manager", "sage": "demand_gen_specialist",
}


def shown(employees: list[dict]) -> list[dict]:
    """The people a founder sees: everyone but a skill whose host is on the same team."""
    roles = {str(e.get("role") or "").lower() for e in employees or []}
    return [e for e in employees or []
            if ABSORBED.get(str(e.get("role") or "").lower()) not in roles]


#: department name -> its modules. Only Marketing is split today; any other department
#: installs whole.
MODULES: dict[str, list[dict]] = {
    "Marketing": [
        {"key": "core", "label": "Core", "always": True,
         "about": "The director, brand strategy, research and analytics - what every team starts from.",
         "roles": ["marketing_director", "brand_strategist", "research_analyst", "marketing_analyst"]},
        {"key": "content", "label": "Content",
         "about": "Articles, blog posts, ad and email copy, design, slide decks and the brand voice.",
         "roles": ["content_writer", "creative_designer", "presentation_specialist",
                   "brand_voice_specialist"]},
        {"key": "seo", "label": "SEO",
         "about": "SEO from technical fixes to keywords and the briefs articles are written from, and being cited by AI search (GEO).",
         "roles": ["seo_specialist", "geo_specialist"]},
        {"key": "social", "label": "Social media",
         "about": "LinkedIn, X, Instagram and Reddit - posts, replies and the calendar.",
         "roles": ["social_media_manager", "reddit_specialist"]},
        {"key": "paid", "label": "Paid and campaigns",
         "about": "Meta and Google ads, landing pages, email programmes and key accounts.",
         "roles": ["campaign_manager", "meta_ads_manager", "google_ads_manager",
                   "demand_gen_specialist", "email_marketing_manager"]},
    ],
}


def modules_of(department: str) -> list[dict] | None:
    return MODULES.get(department)


def module_of(department: str, role: str) -> str:
    """The module a role belongs to; core for a role the map does not know."""
    for module in MODULES.get(department) or []:
        if role in module["roles"]:
            return module["key"]
    return "core"


#: What a department that comes in parts installs when nobody chose: core and content. A path
#: that does not ask (an older client) used to install everyone - twenty-seven people for a
#: company that has never posted anywhere - and the rest is one click away on the Departments page.
DEFAULT = ["content"]


def chosen(department: str, selected: list[str] | None) -> list[str] | None:
    """The module keys to install: core always, plus those asked for that exist.

    None means "no choice was made": the default modules. A department that does not come in
    parts has no modules, and installs whole.
    """
    mods = MODULES.get(department)
    if mods is None:
        return None
    if selected is None:
        selected = DEFAULT
    known = {m["key"] for m in mods}
    return [m["key"] for m in mods if m.get("always") or (m["key"] in selected and m["key"] in known)]


def wanted_roles(department: str, selected: list[str] | None) -> set[str] | None:
    """The roles to install for a choice of modules, or None for everyone."""
    keys = chosen(department, selected)
    if keys is None:
        return None
    return {r for m in MODULES[department] if m["key"] in keys for r in m["roles"]}


def keep(department: str, employees: list[dict], selected: list[str] | None) -> list[dict]:
    """The template employees a choice of modules installs (all of them for a department that
    does not come in parts)."""
    employees = [e for e in employees if e.get("role") not in RETIRED]
    roles = wanted_roles(department, selected)
    if roles is None:
        return list(employees)
    known = {r for m in MODULES[department] for r in m["roles"]}
    return [e for e in employees if e.get("role") in roles or e.get("role") not in known]


def describe(department: str, template_employees: list[dict],
             installed_roles: set[str] | None = None) -> list[dict] | None:
    """The modules as an owner is shown them: who is in each, and whether it is installed."""
    mods = MODULES.get(department)
    if mods is None:
        return None
    by_role = {e.get("role"): e for e in template_employees or [] if e.get("role") not in RETIRED}
    out = []
    for m in mods:
        # A skill is shown as its host (Piper's decks are Jordan's), never as a person.
        people = [{"name": by_role[r].get("name"), "role": r, "avatar": by_role[r].get("avatar")}
                  for r in m["roles"] if r in by_role and r not in ABSORBED]
        entry = {"key": m["key"], "label": m["label"], "about": m["about"],
                 "always": bool(m.get("always")), "people": people}
        if installed_roles is not None:
            entry["installed"] = bool(m.get("always")) or any(r in installed_roles for r in m["roles"])
        out.append(entry)
    return out


def suggest(department: str, task: str) -> list[str]:
    """The optional modules a request needs, as keys - what the install offer ticks to begin with.

    A named choice made by the model from the modules' own descriptions, not a keyword list:
    asked to install Marketing for "a keyword brief" the offer should already have SEO ticked,
    and for "LinkedIn posts" social. The owner can change it before anything installs. Content
    when the model cannot say, so an offer is never empty-handed.
    """
    optional = [m for m in MODULES.get(department) or [] if not m.get("always")]
    default = [m["key"] for m in optional if m["key"] == "content"]
    if not optional or not (task or "").strip():
        return default
    try:
        from app.agents.intent_router import IntentRouter
        listed = "\n".join(f"- {m['key']}: {m['about']}" for m in optional)
        data = IntentRouter._llm_json(
            f"Which parts of the {department} team does this request need?\n{listed}\n"
            "Choose only the parts the request actually needs - usually one.\n\n"
            f"REQUEST:\n{task[:1200]}\n\n"
            'Return JSON: {"modules": ["key", ...]}', max_tokens=60)
        picked = (data or {}).get("modules")
    except Exception:
        return default
    known = {m["key"] for m in optional}
    keys = [str(k).strip().lower() for k in picked] if isinstance(picked, list) else []
    keys = [k for i, k in enumerate(keys) if k in known and k not in keys[:i]]
    return keys or default
