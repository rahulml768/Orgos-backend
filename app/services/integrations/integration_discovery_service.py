"""
Integration Discovery Service - dynamic Pipedream action discovery + execution.

NO hardcoded action lists. For ANY connected provider it asks Pipedream which
actions the app actually exposes, lets the LLM pick the one that fits the user's
goal, fills that action's REAL props from the goal, then runs it via the existing
IntegrationActionService. So a presentation agent creates a Google Slides deck, a
webinar agent a Zoom meeting, a notes agent a Notion page - purely from what each
app offers, decided by the model, not a static map.

The Pipedream component/action endpoints are isolated in _list_actions /
_action_props so they're easy to adjust to the live Connect API.
"""
from __future__ import annotations

import json
import httpx

from app.core.config import (
    PIPEDREAM_CLIENT_ID,
    PIPEDREAM_CLIENT_SECRET,
    PIPEDREAM_PROJECT_ID,
    PIPEDREAM_ENVIRONMENT,
)
from app.core.logger import get_logger

log = get_logger(__name__)
PIPEDREAM_API = "https://api.pipedream.com/v1"


def _run_async(coro):
    """Run an async coroutine from sync code, whether or not a loop is running."""
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)  # no running loop → safe
    # Inside a running loop → execute in a dedicated thread with its own loop.
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(lambda: asyncio.run(coro)).result()


class IntegrationDiscoveryService:

    def __init__(self):
        from app.services.integrations.integration_action_service import IntegrationActionService
        from app.repositories.memory_repository import MemoryRepository
        self._actions = IntegrationActionService()
        self._memory = MemoryRepository()

    # ── Public ────────────────────────────────────────────────────────────────

    def run_for_goal(self, company_id: str, provider: str, goal: str, context: str = "") -> dict:
        """Discover the best action for `goal` on `provider` and execute it.

        If we already created a resource on this provider (e.g. a deck), a follow-up
        that asks to CHANGE it reuses that resource's id and picks an UPDATE action -
        so it EDITS the existing file instead of making a new one. Returns
        {"success": True, "message", "link", "edited"} or {"success": False, "error"}.
        """
        # Check the connection FIRST - before spending two LLM calls and two Pipedream
        # HTTP round-trips picking an action and filling its props, only to discover at
        # the very end (inside IntegrationActionService.execute) that nothing is
        # connected. Fail fast instead.
        from app.utils.provider_utils import resolve_connected_integration, normalize_provider
        from app.repositories.integration_repository import IntegrationRepository

        norm_provider = normalize_provider(provider)
        _, integration = resolve_connected_integration(IntegrationRepository(), company_id, norm_provider)
        if not integration:
            provider_label = provider.replace("_", " ").title()
            return {
                "success": False,
                "needs_reconnect": True,
                "provider": norm_provider,
                "error": f"{provider_label} is not connected yet.",
            }

        try:
            token = self._token()
        except Exception as e:
            log.warning(f"discovery: Pipedream token failed: {e}")
            return {"success": False, "error": "Couldn't reach the integration service."}

        # The most recent resource we made on this provider (None if first time).
        prior = self._recent_resource(company_id, provider)

        app = self._app_slug(provider)
        actions = self._list_actions(token, app, goal)
        if not actions:
            return {"success": False, "no_action": True,
                    "error": f"{provider.replace('_', ' ')} doesn't expose a usable action for this."}

        chosen = self._pick_action(actions, goal, prior)
        if not chosen or not chosen.get("key"):
            return {"success": False, "no_action": True,
                    "error": f"Couldn't determine which {provider.replace('_', ' ')} action to use."}

        schema = self._action_props(token, chosen["key"])
        props = self._fill_props(schema, goal, context, prior)

        try:
            result = _run_async(
                self._actions.execute(company_id, provider, chosen["key"], props)
            )
        except Exception as e:
            log.warning(f"discovery: execute failed: {e}")
            return {"success": False, "error": str(e), "action": chosen["key"]}

        if result.get("success"):
            link = self._extract_link(result.get("data")) or (prior or {}).get("link")
            rid = self._extract_resource_id(result.get("data"), link) or (prior or {}).get("resource_id")
            # Remember it so the NEXT follow-up edits this same resource.
            self._remember_resource(company_id, provider, goal, link, rid, chosen["key"])
            edited = bool(prior and rid and rid == (prior or {}).get("resource_id"))
            return {
                "success": True,
                "message": result.get("message"),
                "link": link,
                "resource_id": rid,
                "edited": edited,
                "action": chosen["key"],
                # The raw component output - needed by read actions (a GA/Search Console
                # report) whose whole point is the returned rows, not a created resource.
                "data": result.get("data"),
            }
        return {"success": False, "error": result.get("error") or "Action failed.",
                "action": chosen["key"]}

    # ── Resource memory (so follow-ups edit, not recreate) ──────────────────────

    def _recent_resource(self, company_id: str, provider: str) -> dict | None:
        """The most recent resource we created on this provider, or None."""
        try:
            rows = self._memory.get_by_type(company_id, "external_resource", limit=25)
        except Exception:
            return None
        for r in rows:  # get_by_type returns newest first
            try:
                d = json.loads(r.get("content") or "{}")
            except Exception:
                continue
            if d.get("provider") == provider and (d.get("resource_id") or d.get("link")):
                return d
        return None

    def _remember_resource(self, company_id: str, provider: str, goal: str,
                           link: str | None, resource_id: str | None, action: str) -> None:
        if not (link or resource_id):
            return
        try:
            self._memory.save(
                company_id, "external_resource",
                title=None,
                content=json.dumps({
                    "provider": provider, "goal": goal[:160],
                    "link": link, "resource_id": resource_id, "action": action,
                }),
                source="integration",
            )
        except Exception as e:
            log.warning(f"discovery: remember_resource failed: {e}")

    def _extract_resource_id(self, data, link: str | None) -> str | None:
        """Best-effort resource id: from the link (Google /d/{id}/ etc.) or any
        id-like key in the result. Generic - no per-provider field map."""
        import re as _re
        if link:
            m = _re.search(r"/d/([A-Za-z0-9_-]{8,})", link) or _re.search(r"[?&]id=([A-Za-z0-9_-]{8,})", link)
            if m:
                return m.group(1)

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if isinstance(v, str) and v and (k.lower() == "id" or k.lower().endswith("id")):
                        return v
                for v in o.values():
                    r = walk(v)
                    if r:
                        return r
            elif isinstance(o, list):
                for v in o:
                    r = walk(v)
                    if r:
                        return r
            return None

        return walk(data)

    # ── Pipedream component/action endpoints (isolated for easy adjustment) ──────

    def _token(self) -> str:
        with httpx.Client(timeout=15) as c:
            res = c.post(
                f"{PIPEDREAM_API}/oauth/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": PIPEDREAM_CLIENT_ID,
                    "client_secret": PIPEDREAM_CLIENT_SECRET,
                },
            )
            res.raise_for_status()
            return res.json()["access_token"]

    def _list_actions(self, token: str, app: str, query: str) -> list[dict]:
        """Actions the app exposes, ranked by Pipedream for the query.
        Returns [{"key","name","description"}]. Best-effort; [] on any failure."""
        # x-pd-environment is REQUIRED by the Connect API - without it every list call
        # 400s with "Environment missing", which silently returned zero actions and made
        # discovery think LinkedIn (and every app) exposed nothing.
        headers = {"Authorization": f"Bearer {token}",
                   "x-pd-environment": PIPEDREAM_ENVIRONMENT}
        url = f"{PIPEDREAM_API}/connect/{PIPEDREAM_PROJECT_ID}/components"

        # Pipedream's component search matches short terms against action names, not long
        # sentences: the full goal ("Publish this post to linkedin: <body>") returns zero,
        # while "post" returns six. So try the query, then progressively simpler forms,
        # then the app's whole catalogue - the LLM picks the right one either way.
        for q in self._query_variants(query):
            try:
                with httpx.Client(timeout=20) as c:
                    res = c.get(url, headers=headers,
                                params={"app": app, "q": q, "limit": 20})
                if res.status_code >= 400:
                    log.warning(f"discovery: list_actions {res.status_code}: {res.text[:160]}")
                    continue
                items = (res.json() or {}).get("data") or []
                out = [{
                    "key": it.get("key") or it.get("id"),
                    "name": it.get("name") or it.get("key"),
                    "description": (it.get("description") or "")[:200],
                } for it in items if it.get("key") or it.get("id")]
                if out:
                    return out
            except Exception as e:
                log.warning(f"discovery: list_actions error (q={q!r}): {e}")
        return []

    @staticmethod
    def _query_variants(query: str) -> list[str]:
        """Search terms to try, most-specific first. A long goal matches nothing in
        Pipedream's component search, so fall back to short action keywords."""
        q = (query or "").strip()
        variants: list[str] = []
        if q:
            variants.append(q[:120])
            head = q.split(":")[0]                       # drop everything after a colon
            words = [w for w in head.split() if len(w) > 2][:3]
            if words:
                variants.append(" ".join(words))
            # A couple of common action verbs present in the goal.
            for verb in ("post", "send", "create", "publish", "message", "share",
                         "tweet", "upload", "add"):
                if verb in q.lower():
                    variants.append(verb)
                    break
        variants.append("")   # last resort: the app's whole catalogue
        seen, out = set(), []
        for v in variants:
            if v not in seen:
                seen.add(v)
                out.append(v)
        return out

    def _action_props(self, token: str, action_key: str) -> list[dict]:
        """The action's configurable_props schema. [] on failure (LLM then infers)."""
        headers = {"Authorization": f"Bearer {token}",
                   "x-pd-environment": PIPEDREAM_ENVIRONMENT}
        url = f"{PIPEDREAM_API}/connect/{PIPEDREAM_PROJECT_ID}/components/{action_key}"
        try:
            with httpx.Client(timeout=20) as c:
                res = c.get(url, headers=headers)
            if res.status_code >= 400:
                return []
            data = res.json()
            comp = data.get("data") if isinstance(data, dict) else data
            props = (comp or {}).get("configurable_props") or []
            # Drop the auth/app prop - that's injected from the connection, not the LLM.
            return [
                {"name": p.get("name"), "type": p.get("type"),
                 "label": p.get("label"), "optional": p.get("optional", False)}
                for p in props
                if p.get("name") and p.get("type") != "app"
            ]
        except Exception as e:
            log.warning(f"discovery: action_props error: {e}")
            return []

    # ── LLM steps (pick action, fill props) ─────────────────────────────────────

    def _goal_wants_edit(self, goal: str, prior: dict | None) -> bool:
        if not prior or not prior.get("resource_id"):
            return False
        g = goal.lower()
        if any(k in g for k in (
            "new deck", "new presentation", "from scratch", "brand new",
            "another deck", "start over", "fresh deck", "create a new",
        )):
            return False
        return any(k in g for k in (
            "update", "change", "edit", "fix", "rename", "replace", "modify",
            "adjust", "tweak", "revise", "correct", "append", "add slide",
        )) or ("title" in g and "new" not in g)

    def _prefer_update_action(self, actions: list[dict]) -> dict | None:
        for a in actions:
            key = (a.get("key") or "").lower()
            if any(x in key for x in ("replace", "insert", "append", "update", "edit")):
                return a
        return None

    def _pick_action(self, actions: list[dict], goal: str, prior: dict | None = None) -> dict | None:
        """LLM chooses the single best action for the goal from the discovered list.
        When a prior resource exists, it may pick an UPDATE action to edit it."""
        from app.agents.base import llm, GROQ_TEMPERATURE_TOOL
        catalog = "\n".join(
            f"  - {a['key']}: {a['name']} - {a['description']}" for a in actions
        )
        prior_note = ""
        if prior and prior.get("resource_id"):
            prior_note = (
                f"\nNOTE: we previously created a resource here (id={prior.get('resource_id')}). "
                "If the goal is to CHANGE / UPDATE / ADD TO / FIX that existing resource, pick an "
                "update/append action. Only pick a create action if the goal is a clearly NEW item.\n"
            )
        msgs = [
            {"role": "system", "content": "You map a goal to ONE tool action. Reply with ONLY the action key."},
            {"role": "user", "content":
                f"Goal: {goal[:300]}\n{prior_note}\nAvailable actions:\n{catalog}\n\n"
                "Return ONLY the single best action key, nothing else."},
        ]
        try:
            resp = llm(msgs, None, GROQ_TEMPERATURE_TOOL, max_tokens=40)
            key = (resp.choices[0].message.content or "").strip().split()[0].strip('`"\'')
        except Exception as e:
            log.warning(f"discovery: pick_action failed: {e}")
            key = ""
        for a in actions:
            if a["key"] == key:
                return a
        if self._goal_wants_edit(goal, prior):
            update_action = self._prefer_update_action(actions)
            if update_action:
                return update_action
        # LLM returned something off - fall back to the top-ranked action.
        return actions[0] if actions else None

    def _fill_props(self, schema: list[dict], goal: str, context: str,
                    prior: dict | None = None) -> dict:
        """LLM fills the action's real props from the goal. Only schema keys are kept.
        When editing a prior resource, its id is provided so the LLM puts it in the
        action's id field."""
        from app.agents.base import llm, GROQ_TEMPERATURE_TOOL
        if not schema:
            # No schema available → let the LLM propose generic fields from the goal.
            fields_desc = "(schema unavailable - infer sensible fields like title/content)"
            allowed: set[str] | None = None
        else:
            fields_desc = "\n".join(
                f"  - {p['name']} ({p.get('type','string')})"
                + ("" if p.get("optional") else " [required]")
                + (f": {p['label']}" if p.get("label") else "")
                for p in schema
            )
            allowed = {p["name"] for p in schema}
        prior_note = ""
        if prior and prior.get("resource_id"):
            prior_note = (
                f"This EDITS an existing resource: id={prior.get('resource_id')}"
                + (f", link={prior.get('link')}" if prior.get("link") else "")
                + ". Put that id in the action's id/target field. Change only what the goal asks.\n"
            )
        msgs = [
            {"role": "system", "content":
                "You fill an action's inputs from the user's goal. Return ONLY a JSON object "
                "mapping field name → value. Use only the listed fields. Invent no placeholders."},
            {"role": "user", "content":
                f"Goal: {goal[:400]}\n"
                + (f"Context: {context[:300]}\n" if context else "")
                + prior_note
                + f"\nFields:\n{fields_desc}\n\nReturn ONLY the JSON object."},
        ]
        try:
            resp = llm(msgs, None, GROQ_TEMPERATURE_TOOL, max_tokens=600)
            raw = (resp.choices[0].message.content or "").strip()
            import re as _re
            raw = _re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=_re.MULTILINE).strip()
            s, e = raw.find("{"), raw.rfind("}")
            data = json.loads(raw[s:e + 1]) if s != -1 and e > s else {}
        except Exception as ex:
            log.warning(f"discovery: fill_props failed: {ex}")
            data = {}
        if not isinstance(data, dict):
            return {}
        if allowed is not None:
            data = {k: v for k, v in data.items() if k in allowed}
        return {k: v for k, v in data.items() if v not in (None, "")}

    # ── Helpers ─────────────────────────────────────────────────────────────────

    def _app_slug(self, provider: str) -> str:
        """The Pipedream app slug for listing components. Defaults to the provider id;
        falls back to the component app-prop name when they differ.

        Asked of the integrations package rather than of Pipedream's executor directly -
        same answer, one import site, and the day discovery runs on another backend the
        only change here is the backend name.
        """
        from app.integrations.actions import toolkit
        return toolkit(provider, "pipedream")

    def _extract_link(self, data) -> str | None:
        """Best-effort: find a URL the result returned (e.g. the created doc link)."""
        if not isinstance(data, (dict, list)):
            return None
        import re as _re
        blob = json.dumps(data)[:4000]
        m = _re.search(r"https?://[^\s\"'\\]+", blob)
        return m.group(0) if m else None
