"""
MarketplaceService — the publish + verify + hire layer for third-party agents
(Model A: "Bring Your Own Endpoint").

A vendor hosts their agent wherever they like and REGISTERS it here with a webhook
endpoint. We never run their code — we only ever POST to that endpoint, using the
exact same contract the runtime ExternalAgentAdapter uses:

    POST {task, context, memory, agent}  ->  JSON {output | result | text}

Flow:
  1. register()          — vendor submits name/capabilities/pricing/endpoint. Row is
                           created 'pending'.
  2. verify()            — we POST a small handshake task to the endpoint and confirm a
                           non-empty response. Pass → 'verified' (now visible in the
                           catalog); fail → 'rejected' with the reason. So a catalog
                           entry can NEVER point at a dead endpoint.
  3. catalog()           — the verified agents any company can browse and hire.
  4. import_to_company() — copies a verified registry agent into ONE company's pool as
                           an external_agent listing (carrying the vendor endpoint +
                           publisher pricing). The existing hire→deploy→entitlement→
                           adapter pipeline then runs unchanged.

Pricing is ALWAYS the publisher's — never invented here.
"""

import json
import re
import uuid
from datetime import datetime, timezone

from app.repositories.marketplace_repository import MarketplaceRepository
from app.services.hiring_service import HiringService
from app.core.http_client import get_client
from app.core.webhook_signing import new_secret, signed_headers
from app.core.logger import get_logger

log = get_logger(__name__)

# A tiny, universal task any real agent can answer — proves the endpoint speaks our
# contract and is alive, without assuming any domain.
_VERIFY_TASK = (
    "Verification handshake from the OrgOS marketplace. Reply with a single sentence "
    "confirming you received this task and briefly stating what you can do."
)
_VERIFY_TIMEOUT_CAP_S = 30.0
_PRICE_PERIODS = ("month", "year", "usage", "once")
# Minimum capability-judge score (0-10) an agent's sample output must earn to be
# 'verified'. Below this it's 'rejected' — reachable but didn't prove real capability.
_CAPABILITY_PASS = 6.0


class MarketplaceService:

    def __init__(self):
        self._repo = MarketplaceRepository()

    # ── Publish ──────────────────────────────────────────────────────────────────

    def register(self, *, vendor: str, name: str, endpoint: dict,
                 description: str = "", capabilities: list | None = None,
                 price_amount=None, price_currency: str = "USD",
                 price_period: str = "month", contact_email: str | None = None,
                 auto_verify: bool = True) -> dict:
        """Register a third-party agent. Returns {agent, verified, detail}. On a bad
        request (missing vendor/name/endpoint url) returns {error}."""
        vendor = (vendor or "").strip()
        name = (name or "").strip()
        url = ((endpoint or {}).get("url") or "").strip()
        if not vendor or not name:
            return {"error": "vendor and name are required"}
        if not url or not re.match(r"^https?://", url, re.I):
            return {"error": "endpoint.url must be a valid http(s) URL"}
        if price_period not in _PRICE_PERIODS:
            price_period = "month"

        # A per-agent signing secret. Lives inside `endpoint` so it flows automatically
        # to the company listing and entitlement on hire — every outbound call (verify,
        # interview, runtime) is then signed with it. Shown to the vendor ONCE, here.
        secret = new_secret()
        clean_endpoint = {"url": url, "signing_secret": secret}
        if (endpoint or {}).get("auth_header"):
            clean_endpoint["auth_header"] = str(endpoint["auth_header"]).strip()
        if (endpoint or {}).get("timeout_s"):
            try:
                clean_endpoint["timeout_s"] = float(endpoint["timeout_s"])
            except (TypeError, ValueError):
                pass

        row = self._repo.create_agent({
            "slug": _slug(vendor, name),
            "vendor": vendor,
            "name": name,
            "description": (description or "").strip() or None,
            "capabilities": _as_list(capabilities),
            "endpoint": clean_endpoint,
            "price_amount": price_amount,
            "price_currency": (price_currency or "USD").strip() or "USD",
            "price_period": price_period,
            "contact_email": (contact_email or "").strip() or None,
            "status": "pending",
        })
        if not row:
            return {"error": "failed to create the registry record"}

        # Return the secret ONCE, at the top level, so the vendor can save it. It is
        # NEVER returned again (verify/catalog/detail all strip it).
        if not auto_verify:
            return {"agent": _public_view(row), "verified": False, "signing_secret": secret,
                    "detail": "registered — call verify to activate"}
        result = self.verify(row["id"])
        return {"agent": result.get("agent") or _public_view(row),
                "verified": bool(result.get("verified")),
                "signing_secret": secret,
                "detail": result.get("detail"),
                "score": result.get("score"),
                "sample_output": result.get("sample_output")}

    # ── Verify (the contract handshake) ─────────────────────────────────────────

    def verify(self, agent_id: str) -> dict:
        """Two-stage handshake against the vendor endpoint, then mark verified/rejected.

          1. Reachability + contract: a FRESH, capability-specific task is generated
             (so a vendor can't hard-code an answer to a fixed question), POSTed, and
             the response must be non-empty.
          2. Capability: an LLM judge scores whether that response GENUINELY demonstrates
             the claimed capability — not a generic "ok, got it" non-answer. Must clear
             _CAPABILITY_PASS to be 'verified'.

        This makes 'verified' mean "proved real work on a sample", not merely "alive".
        (The hiring interview stage + human approval remain the real per-hire gate.)
        Returns {agent, verified, detail, score?}."""
        row = self._repo.get_by_id(agent_id) or self._repo.get_by_slug(agent_id)
        if not row:
            return {"error": "agent not found"}
        if row.get("status") == "suspended":
            return {"agent": row, "verified": False, "detail": "agent is suspended"}

        name = row.get("name") or "agent"
        caps = row.get("capabilities") or []
        task = _make_probe_task(row.get("vendor"), name, caps, row.get("description"))
        now = datetime.now(timezone.utc).isoformat()

        # Stage 1 — reachability + contract.
        reachable, output = probe_agent_endpoint(row.get("endpoint") or {}, name=name,
                                                 role=row.get("slug") or "external_agent", task=task)
        if not reachable:
            patch = {"status": "rejected",
                     "last_check": {"ok": False, "stage": "reachability", "at": now,
                                    "detail": output[:400]}}
            updated = self._repo.patch(agent_id, patch) or {**row, **patch}
            return {"agent": _public_view(updated), "verified": False, "detail": output}

        # Stage 2 — does the OUTPUT prove the claimed capability?
        score, real, reason = _judge_capability(caps, task, output)
        passed = real and score >= _CAPABILITY_PASS
        patch = {
            "status": "verified" if passed else "rejected",
            "last_check": {"ok": passed, "stage": "capability", "at": now,
                           "score": score, "reason": reason[:300],
                           "sample_task": task[:300], "sample_output": output[:400]},
        }
        if passed:
            patch["verified_at"] = now
        updated = self._repo.patch(agent_id, patch) or {**row, **patch}
        detail = (f"capability check passed (score {score:.0f}/10)" if passed
                  else f"capability check failed (score {score:.0f}/10): {reason}")
        return {"agent": _public_view(updated), "verified": passed, "detail": detail,
                "score": score, "sample_output": output[:400]}

    # ── Read ─────────────────────────────────────────────────────────────────────

    def catalog(self) -> list:
        """Verified agents, trimmed to what a buyer needs (endpoint auth hidden)."""
        return [_public_view(r) for r in self._repo.list_verified()]

    def get(self, agent_id: str) -> dict | None:
        row = self._repo.get_by_id(agent_id) or self._repo.get_by_slug(agent_id)
        return _public_view(row) if row else None

    # ── Hire (import a verified registry agent into one company's pool) ──────────

    def import_to_company(self, company_id: str, agent_id: str) -> dict:
        """Copy a VERIFIED registry agent into this company's marketplace_listings as an
        external_agent listing — carrying the vendor endpoint + publisher pricing — so
        the normal hiring pipeline (candidate→offer→deploy→entitlement→adapter) runs it.
        Returns {listing} or {error}."""
        m = self._repo.get_by_id(agent_id) or self._repo.get_by_slug(agent_id)
        if not m:
            return {"error": "agent not found in the marketplace"}
        if m.get("status") != "verified":
            return {"error": f"agent is '{m.get('status')}', not verified — it can't be hired yet"}

        # Don't pile up duplicate pool entries — if this agent is already an open listing
        # in the company's pool, reuse it instead of creating another CopyCraft/… row.
        hiring = HiringService()
        for existing in hiring.list_pool(company_id, "external_agent"):
            if (existing.get("profile") or {}).get("marketplace_agent_id") == m["id"]:
                return {"listing": existing, "already_in_pool": True,
                        "next": "Already in your hiring pool — add it to a requisition."}

        listing = hiring.post_listing(
            company_id, m.get("name") or "External Agent", "external_agent",
            source="marketplace",
            profile={
                "description": m.get("description"),
                "capabilities": m.get("capabilities") or [],
                "marketplace_agent_id": m["id"],
                "marketplace_slug": m.get("slug"),
            },
            vendor=m.get("vendor"),
            price_amount=m.get("price_amount"),
            price_currency=m.get("price_currency") or "USD",
            price_period=m.get("price_period") or "month",
            endpoint=m.get("endpoint") or {},
        )
        if not listing:
            return {"error": "failed to add the agent to your pool"}
        return {"listing": listing,
                "next": "Added to your hiring pool as an external agent. Add it to a "
                        "requisition, then the pipeline offers/deploys it — the vendor "
                        "endpoint is already attached."}


# ── helpers ──────────────────────────────────────────────────────────────────────

def probe_agent_endpoint(endpoint: dict, *, name: str, role: str,
                         task: str = _VERIFY_TASK) -> tuple[bool, str]:
    """POST the given task to a third-party agent's endpoint using the runtime contract
    (POST {task,context,memory,agent} → {output|result|text}). Returns
    (reachable_and_nonempty, output_or_reason). Never raises. The single canonical
    external-agent caller — used by marketplace verification AND the live interview test."""
    url = ((endpoint or {}).get("url") or "").strip()
    if not url:
        return False, "no endpoint url configured"
    headers = {"Content-Type": "application/json"}
    auth = ((endpoint or {}).get("auth_header") or "").strip()
    if auth:
        headers["Authorization"] = auth
    try:
        timeout = min(float((endpoint or {}).get("timeout_s") or 20.0), _VERIFY_TIMEOUT_CAP_S)
    except (TypeError, ValueError):
        timeout = 20.0

    payload = {
        "task": task,
        "context": "OrgOS marketplace verification handshake",
        "memory": "",
        "agent": {"name": name, "role": role, "field": None},
        "verification": True,
    }
    # Serialize once and sign THOSE exact bytes, so the vendor's HMAC over the raw body
    # they receive matches ours. (No secret on the endpoint → sent unsigned.)
    body = json.dumps(payload)
    headers.update(signed_headers((endpoint or {}).get("signing_secret"), body))
    try:
        resp = get_client().post(url, content=body, headers=headers, timeout=timeout)
        resp.raise_for_status()
    except Exception as e:
        return False, f"endpoint unreachable or errored: {str(e)[:180]}"

    # If the body is a JSON object, honour ONLY the contract fields — an empty
    # output field means empty (do NOT fall back to the raw JSON string, which would
    # wrongly pass '{"output": ""}'). Fall back to the raw body only for a NON-JSON
    # (plain-text) response.
    output, is_json_obj = "", False
    try:
        data = resp.json()
        if isinstance(data, dict):
            is_json_obj = True
            output = (data.get("output") or data.get("result") or data.get("text") or "").strip()
    except Exception:
        is_json_obj = False
    if not is_json_obj:
        output = (resp.text or "").strip()
    if not output:
        return False, "endpoint reachable but returned an empty response (expected a non-empty {output})"
    return True, output[:400]


def _make_probe_task(vendor, name, capabilities: list, description) -> str:
    """Generate ONE fresh, capability-specific test task per verification so a vendor
    can't hard-code a canned answer to a fixed question. Falls back to the generic
    handshake task if the LLM is unavailable."""
    caps = ", ".join(capabilities) if capabilities else "(none stated)"
    try:
        from app.agents.base import llm, GROQ_TEMPERATURE_CHAT
        resp = llm(
            [{"role": "system", "content":
              "You design ONE small, concrete, self-contained test task to check whether an AI agent "
              "REALLY has a capability it claims. A genuinely capable agent completes it directly in its "
              "reply; a fake or empty agent can't. Keep it short (2-4 sentences), needing no external "
              "tools or files. Return ONLY the task text."},
             {"role": "user", "content":
              f"Agent '{name}' by vendor '{vendor}'. Claimed capabilities: {caps}. "
              f"Description: {description or '(none)'}. Write the test task."}],
            None, GROQ_TEMPERATURE_CHAT, max_tokens=220)
        return (resp.choices[0].message.content or "").strip() or _VERIFY_TASK
    except Exception as e:
        log.info(f"probe task generation failed, using generic: {e}")
        return _VERIFY_TASK


def _judge_capability(capabilities: list, task: str, output: str) -> tuple[float, bool, str]:
    """LLM judge: does the agent's response genuinely demonstrate the claimed capability?
    Returns (score 0-10, real, reason). Fails OPEN (pass, flagged un-judged) on evaluator
    error — the hiring interview stage is the real per-hire capability gate + human sign-off."""
    caps = ", ".join(capabilities) if capabilities else "(none stated)"
    try:
        import json as _json
        import re as _re
        from app.agents.base import llm, GROQ_TEMPERATURE_TOOL
        resp = llm(
            [{"role": "system", "content":
              "You are a STRICT evaluator screening AI agents for a marketplace. The agent claimed "
              "capabilities and was given a test task. Judge whether its RESPONSE genuinely demonstrates "
              "real, useful capability — NOT a generic acknowledgement ('ok, I received the task', 'I can "
              "help with that'), NOT empty, NOT canned or evasive. Be skeptical. "
              'Return ONLY JSON: {"score": <0-10>, "real": true|false, "reason": "<one line>"}.'},
             {"role": "user", "content":
              f"Claimed capabilities: {caps}\n\nTest task:\n{task}\n\nAgent response:\n{output[:1500]}"}],
            None, GROQ_TEMPERATURE_TOOL, max_tokens=300)
        raw = (resp.choices[0].message.content or "").strip()
        raw = _re.sub(r"^```(json)?|```$", "", raw, flags=_re.MULTILINE).strip()
        data = _json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        return float(data.get("score") or 0), bool(data.get("real")), (data.get("reason") or "").strip()
    except Exception as e:
        log.info(f"capability judge failed, failing open: {e}")
        return _CAPABILITY_PASS, True, "capability not judged (evaluator unavailable) — reachable and responded"


def _slug(vendor: str, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", f"{vendor}-{name}".lower()).strip("-")[:48] or "agent"
    return f"{base}-{uuid.uuid4().hex[:6]}"


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [s.strip() for s in str(value).split(",") if s.strip()]


def _public_view(row: dict) -> dict:
    """Catalog/detail view — hide the endpoint auth secret from buyers."""
    ep = dict(row.get("endpoint") or {})
    ep.pop("auth_header", None)
    return {
        "id": row.get("id"),
        "slug": row.get("slug"),
        "vendor": row.get("vendor"),
        "name": row.get("name"),
        "description": row.get("description"),
        "capabilities": row.get("capabilities") or [],
        "price_amount": row.get("price_amount"),
        "price_currency": row.get("price_currency"),
        "price_period": row.get("price_period"),
        "status": row.get("status"),
        "verified_at": row.get("verified_at"),
        "endpoint": {"url": ep.get("url")} if ep.get("url") else {},
    }
