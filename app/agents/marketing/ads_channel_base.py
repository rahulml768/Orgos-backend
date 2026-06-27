"""Shared base for platform ad managers (Meta / Google) — no Parker overlap."""

from __future__ import annotations

from app.agents.base import EmployeeAgent, MEM_SNIPPET_CHARS
from app.repositories.campaign_repository import CampaignRepository
from app.services.ads_platform_service import AdsPlatformService
from app.services.research_deliverable_service import ResearchDeliverableService
from app.core.logger import get_logger

log = get_logger(__name__)

_METRICS_KEYS = ("spend_today", "conversions", "cpa", "roas", "ctr", "clicks", "impressions")
_METRICS_CAP = 600


def _compact_metrics(metrics: dict, *, cap: int = _METRICS_CAP) -> str:
    """Deterministic, token-bounded metrics string for LLM evidence."""
    if not metrics:
        return "(no data)"
    parts = [f"{k}={metrics[k]}" for k in _METRICS_KEYS if k in metrics and metrics[k] is not None]
    extra = [f"{k}={v}" for k, v in metrics.items()
             if k not in _METRICS_KEYS and k not in ("source_action", "platform") and v is not None]
    out = ", ".join(parts + extra)
    return out[:cap] if len(out) > cap else out


class AdsChannelAgent(EmployeeAgent):
    """Channel executor — deep platform work only; no launch/guardrails/cross-channel."""

    PLATFORM: str = ""
    PLATFORM_LABEL: str = ""

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        self._ads = AdsPlatformService()
        self._files = ResearchDeliverableService()
        self._campaigns = CampaignRepository()
        self._artifacts: list[dict] = []
        self._targets_cache: dict[str, list[dict]] = {}

    # ── Dynamic role brief (not static) ───────────────────────────────────────

    def _channel_brief(self) -> str:
        connected = self.provider_connected(self.PLATFORM)
        active = self._campaigns.get_active(self.company_id) if connected else []
        platform_camps = [c for c in active if (c.get("platform") or "").lower() == self.PLATFORM]

        status_line = (
            f"Platform status: {'CONNECTED' if connected else 'NOT CONNECTED'}. "
            f"Active campaigns: {len(platform_camps)}."
        )

        return (
            f"You are the {self.PLATFORM_LABEL} specialist — platform execution ONLY.\n"
            f"{status_line}\n"
            "DO NOT: launch campaigns, pause live spend, set guardrails, allocate cross-channel "
            "budget, or write 30-day plans (Parker / Taylor own that).\n"
            "DO: structure, targeting/keywords, creatives/copy, live platform insights, "
            "account audits, placement/bid proposals (recommendations only — Parker approves spend).\n"
            "MEMORY: ALWAYS recall before starting work — build on past learnings, don't repeat. "
            "save_learning after every deliverable with the key takeaway.\n"
            "Deliverables must include exported files (CSV/xlsx), not chat-only advice."
        )

    def _role_brief(self) -> str:
        return self._channel_brief()

    # ── Context-aware llm_json (company + memory injected) ────────────────────

    def _llm_json_ctx(self, instruction: str, evidence: str = "",
                      *, max_tokens: int = 1800, recall_query: str = "") -> dict:
        """Like llm_json but prepends company context + relevant memory so the LLM
        doesn't operate in a vacuum."""
        ctx_parts: list[str] = []

        if recall_query:
            try:
                mem_rows = self._memory.search(self.company_id, recall_query, limit=3)
                dept = self._memory.get_department_memory(self.company_id, self._dept_id, 2)
                mine = self._memory.get_agent_memory(self.company_id, self._agent_id, 2)
                for bucket in (mem_rows, dept, mine):
                    for r in (bucket or []):
                        c = (r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                        if c:
                            ctx_parts.append(f"- {c}")
            except Exception:
                pass

        context_block = ""
        if ctx_parts:
            context_block = "CONTEXT (past learnings — build on this):\n" + "\n".join(ctx_parts[:8]) + "\n\n"

        enriched_evidence = context_block + evidence if evidence else context_block
        return self.llm_json(instruction, enriched_evidence.strip(), max_tokens=max_tokens)

    # ── Auto-save key learnings ───────────────────────────────────────────────

    def _auto_save(self, summary: str) -> None:
        """Persist a compact learning from the deliverable."""
        if not summary or len(summary) < 20:
            return
        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type="agent_learning",
                title=f"{self.ROLE} learning",
                content=summary[:320],
                source=f"agent:{self.ROLE}",
                department_id=self._dept_id,
                agent_id=self._agent_id,
            )
        except Exception as e:
            log.warning(f"auto_save failed: {e}")

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _search_context(self, query: str, *, max_results: int = 3) -> str:
        try:
            out = self._search.search(self.company_id, query, max_results=max_results)
            lines = []
            for r in (out.get("results") or [])[:max_results]:
                title = r.get("title") or ""
                snippet = (r.get("content") or r.get("snippet") or "")[:280]
                if title or snippet:
                    lines.append(f"- {title}: {snippet}")
            return "\n".join(lines)
        except Exception as e:
            log.warning(f"search_context failed: {e}")
            return ""

    def _require_connected(self) -> tuple[dict, dict] | None:
        if not self.provider_connected(self.PLATFORM):
            return (
                {
                    "success": False,
                    "status": "not_connected",
                    "message": f"{self.PLATFORM_LABEL} is not connected — connect it in Integrations.",
                },
                {
                    "type": "connect_tool_suggestion",
                    "provider": self.PLATFORM,
                    "reason": f"to run {self.PLATFORM_LABEL} tools",
                    "agent": self.node.get("role"),
                },
            )
        return None

    def _campaign_targets(self, name_filter: str = "") -> list[dict]:
        cache_key = name_filter.strip().lower()
        if cache_key in self._targets_cache:
            return self._targets_cache[cache_key]

        needle = cache_key
        active = self._campaigns.get_active(self.company_id)
        hits = [
            c for c in active
            if (c.get("platform") or "").lower() == self.PLATFORM
            and (not needle or needle in (c.get("name") or "").lower())
        ]
        result = hits if hits else [{"platform": self.PLATFORM, "name": "account_level"}]
        self._targets_cache[cache_key] = result
        return result

    def _fetch_compact_metrics(self, campaign: dict) -> str:
        """Fetch + return bounded string (not raw dict dump)."""
        metrics = self._ads.fetch_metrics_sync(self.company_id, campaign) or {}
        if metrics and campaign.get("id"):
            self._campaigns.record_metrics(campaign["id"], self.company_id, metrics)
        return _compact_metrics(metrics)

    # ── Shared tools ──────────────────────────────────────────────────────────

    def _pull_platform_insights(self, args: dict, *, tool_name: str) -> tuple[dict, dict]:
        blocked = self._require_connected()
        if blocked:
            return blocked

        name_filter = (args.get("campaign") or "").strip()
        targets = self._campaign_targets(name_filter)
        rows_out: list[dict] = []
        table: list[list] = []

        for camp in targets:
            metrics = self._ads.fetch_metrics_sync(self.company_id, camp) or {}
            if metrics and camp.get("id"):
                self._campaigns.record_metrics(camp["id"], self.company_id, metrics)
            row = {"campaign": camp.get("name"), "metrics": metrics}
            rows_out.append(row)
            table.append([
                camp.get("name"),
                metrics.get("spend_today", "—"),
                metrics.get("conversions", "—"),
                metrics.get("cpa", "—"),
                metrics.get("roas", "—"),
                metrics.get("ctr", "—"),
                metrics.get("clicks", "—"),
                metrics.get("impressions", "—"),
            ])

        manifest = self._publish_table(
            f"{self.PLATFORM_LABEL} live insights",
            ["campaign", "spend_today", "conversions", "cpa", "roas", "ctr", "clicks", "impressions"],
            table,
        )
        return (
            {
                "success": True,
                "platform": self.PLATFORM,
                "campaigns_checked": len(rows_out),
                "insights": rows_out,
                "artifacts": manifest["files"] if manifest else [],
                "instruction": (
                    "Present live platform metrics only (not estimates). "
                    "Name exported files. Parker handles guardrails / cross-channel view."
                ),
            },
            {"type": tool_name, "platform": self.PLATFORM, "count": len(rows_out),
             "agent": self.node.get("role")},
        )

    # ── File publishing ───────────────────────────────────────────────────────

    def _publish_table(self, title: str, headers: list[str], rows: list[list]) -> dict | None:
        if not rows:
            return None
        manifest = self._files.write_table(
            self.company_id,
            agent_role=self.node.get("role") or "",
            department_id=self._dept_id,
            title=title,
            headers=headers,
            rows=rows,
        )
        self._artifacts.append(manifest)
        return manifest

    def _err(self, tool_name: str, msg: str) -> tuple[dict, dict]:
        return {"error": msg}, {"type": "error", "tool": tool_name, "agent": self.node.get("role")}

    def _empty_llm(self, tool_name: str) -> tuple[dict, dict]:
        return (
            {"error": "LLM returned empty — retry or provide more context."},
            {"type": "error", "tool": tool_name, "agent": self.node.get("role")},
        )

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        if self._artifacts:
            base["artifacts"] = self._artifacts
            names = sorted({f["name"] for a in self._artifacts for f in a.get("files", [])})
            if names and not any(n in output for n in names):
                base["output"] = base["output"].rstrip() + "\n\n**Files:** " + ", ".join(names)
        return base
