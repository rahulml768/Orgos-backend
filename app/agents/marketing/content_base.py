"""Shared base for content-side marketing agents (SEO, Content Writer, Brand Voice).

Memory-aware LLM calls, auto-save, file publishing, and dynamic role briefs
(company + team memory status — not static-only prompts).
"""

from __future__ import annotations

from app.agents.base import EmployeeAgent, MEM_SNIPPET_CHARS
from app.services.research_deliverable_service import ResearchDeliverableService
from app.services.content_quality import ContentQuality
from app.core.logger import get_logger

log = get_logger(__name__)

_WEB_CAP = 720          # max chars of web evidence per tool call
_MEM_CTX_CAP = 8        # max memory lines injected into LLM
_RESULT_SAMPLE = 3        # max items returned in tool JSON (full data is in files)


class ContentBaseAgent(EmployeeAgent):
    """Shared executor base for content-side marketing specialists."""

    ROLE: str = ""

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        self._files = ResearchDeliverableService()
        self._quality = ContentQuality()
        self._artifacts: list[dict] = []
        self._mem_cache: dict[str, list] = {}
        # Full prose deliverable to show the user IN CHAT (not just a summary).
        self._primary_deliverable: str = ""

    # ── Dynamic role brief (not static) ───────────────────────────────────────

    def _specialty_brief(self) -> str:
        """Subclass hook — role-specific DO/DON'T rules."""
        return ""

    def _role_brief(self) -> str:
        return self._content_brief()

    def _content_brief(self) -> str:
        specialty = self._specialty_brief()
        status = self._live_status()
        return (
            f"{specialty}\n"
            f"STATUS: {status}\n"
            "MEMORY: recall before starting — build on past work, don't repeat. "
            "save_learning after every deliverable.\n"
            "OUTPUT: produce the FULL finished deliverable as readable text the user can see in chat. "
            "Prose (blogs, landing pages, posts) → readable .md, never a spreadsheet. "
            "Structured data (calendars, email sequences, ad variants) → CSV/xlsx tables."
        )

    def _live_status(self) -> str:
        """Lightweight, cached snapshot of memory + role-specific context."""
        parts: list[str] = []
        try:
            mine = self._cached_mem("agent", lambda: self._memory.get_agent_memory(
                self.company_id, self._agent_id, 3))
            dept = self._cached_mem("dept", lambda: self._memory.get_department_memory(
                self.company_id, self._dept_id, 2))
            if mine:
                parts.append(f"your past work: {len(mine)} entries")
            if dept:
                parts.append(f"team memory: {len(dept)} entries")
        except Exception:
            pass

        extra = self._role_status_extra()
        if extra:
            parts.append(extra)

        if self._artifacts:
            parts.append(f"files this run: {len(self._artifacts)}")

        return ", ".join(parts) if parts else "no prior memory — save learnings after first deliverable"

    def _role_status_extra(self) -> str:
        """Override for role-specific dynamic hints (brand voice on file, etc.)."""
        return ""

    def _cached_mem(self, key: str, fetcher) -> list:
        if key not in self._mem_cache:
            try:
                self._mem_cache[key] = fetcher() or []
            except Exception:
                self._mem_cache[key] = []
        return self._mem_cache[key]

    # ── Context-aware LLM (company + memory + evidence) ───────────────────────

    def _llm_json_ctx(self, instruction: str, evidence: str = "",
                      *, max_tokens: int = 2400, recall_query: str = "") -> dict:
        ctx_parts: list[str] = []
        query = recall_query or instruction[:80]

        try:
            company = self._memory.search(self.company_id, query, limit=2)
            for r in (company or []):
                c = (r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                if c:
                    ctx_parts.append(f"[company] {c}")
        except Exception:
            pass

        if recall_query:
            try:
                mem_rows = self._memory.search(self.company_id, recall_query, limit=3)
                dept = self._memory.get_department_memory(self.company_id, self._dept_id, 2)
                mine = self._memory.get_agent_memory(self.company_id, self._agent_id, 2)
                for bucket in (mem_rows, dept, mine):
                    for r in (bucket or []):
                        c = (r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                        if c and c not in {p[10:] for p in ctx_parts if p.startswith("[company]")}:
                            ctx_parts.append(f"- {c}")
            except Exception:
                pass

        extra_ctx = self._extra_llm_context(recall_query)
        if extra_ctx:
            ctx_parts.insert(0, extra_ctx)

        context_block = ""
        if ctx_parts:
            context_block = "CONTEXT:\n" + "\n".join(ctx_parts[:_MEM_CTX_CAP]) + "\n\n"

        trimmed_evidence = evidence[:_WEB_CAP] if evidence else ""
        enriched = context_block + trimmed_evidence if trimmed_evidence else context_block
        return self.llm_json(instruction, enriched.strip(), max_tokens=max_tokens)

    def _extra_llm_context(self, recall_query: str) -> str:
        """Subclass hook — e.g. Blake injects brand voice snippets."""
        return ""

    def _brand_voice_snippet(self, *, limit: int = 1) -> str:
        """Compact brand-voice line for ops agents (Elliot, Quinn) adapting copy."""
        try:
            rows = self._memory.search(self.company_id, "brand voice guidelines tone", limit=limit)
            lines = [(r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                return "BRAND VOICE (honour):\n" + "\n".join(f"- {c}" for c in lines)
        except Exception:
            pass
        return ""

    @staticmethod
    def _file_instruction(what: str) -> str:
        return f"Present the {what}. Name the exported CSV/xlsx file(s)."

    # ── Memory persistence ──────────────────────────────────────────────────────

    def _auto_save(self, summary: str) -> None:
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
            self._mem_cache.clear()
        except Exception as e:
            log.warning(f"auto_save failed: {e}")

    # ── File publishing ─────────────────────────────────────────────────────────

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

    # ── Human-touch quality gate ────────────────────────────────────────────────

    # destination -> the voice the quality gate humanises toward
    _DEST_TYPE = {
        "blog": "blog", "blog_post": "blog",
        "website": "website", "website_post": "website", "landing": "website",
        "third_party": "third_party", "guest": "third_party", "guest_post": "third_party",
    }

    def _humanize_publish(self, title: str, full_text: str, *, destination: str = "blog") -> dict | None:
        """Run prose through the human-touch gate (grammar + de-AI + meaning guard),
        publish the polished .md, and return the quality report. Meaning never changes."""
        if not full_text or len(full_text) < 200:
            return None
        content_type = self._DEST_TYPE.get((destination or "blog").lower(), "blog")
        report = self._quality.polish(full_text, content_type)
        manifest = self._files.write_doc(
            self.company_id,
            agent_role=self.node.get("role") or "",
            department_id=self._dept_id,
            title=title,
            markdown=report["final"],
        )
        self._artifacts.append(manifest)
        return report

    # ── Helpers ─────────────────────────────────────────────────────────────────

    def _get_team_assets(self, query: str = "", platform: str = "", limit: int = 5) -> list[dict]:
        """Retrieve stored visual assets from the Creative Designer's library."""
        try:
            from app.services.asset_generation_service import AssetGenerationService
            svc = AssetGenerationService()
            return svc.find_assets(
                self.company_id, query=query, platform=platform, limit=limit)
        except Exception as e:
            log.warning(f"_get_team_assets failed: {e}")
            return []

    def _search_web(self, query: str, *, max_results: int = 3) -> str:
        try:
            out = self._search.search(self.company_id, query, max_results=max_results)
            results = out.get("results") or ""
            if isinstance(results, str):
                return results[:_WEB_CAP]
            lines = []
            for r in results[:max_results]:
                title = r.get("title") or ""
                snippet = (r.get("content") or r.get("snippet") or "")[:240]
                if title or snippet:
                    lines.append(f"- {title}: {snippet}")
            return "\n".join(lines)[:_WEB_CAP]
        except Exception as e:
            log.warning(f"search_web failed: {e}")
            return ""

    @staticmethod
    def _opt(label: str, value: str | None) -> str:
        v = (value or "").strip()
        return f", {label}: {v}" if v else ""

    @staticmethod
    def _opt_list(label: str, items: list | None) -> str:
        vals = [str(x).strip() for x in (items or []) if str(x).strip()]
        return f", {label}: {', '.join(vals)}" if vals else ""

    def _sample(self, items: list, k: int = _RESULT_SAMPLE) -> list:
        return items[:k] if items else []

    def _push_to_product_calendar(
        self,
        slots: list[dict],
        *,
        default_status: str = "draft",
    ) -> list[dict]:
        """Write slots to marketing_calendar_items for the Planner UI."""
        if not slots:
            return []
        try:
            from app.services.calendar_service import CalendarService
            return CalendarService().ingest_agent_slots(
                self.company_id,
                self._dept_id,
                slots,
                author_name=self.node.get("name") or "Agent",
                author_role=self.node.get("role") or self.ROLE,
                default_status=default_status,
            )
        except Exception as e:
            log.warning(f"push_to_product_calendar failed: {e}")
            return []

    def _err(self, tool_name: str, msg: str) -> tuple[dict, dict]:
        return {"error": msg}, {"type": "error", "tool": tool_name, "agent": self.ROLE}

    def _empty_llm(self, tool_name: str) -> tuple[dict, dict]:
        return (
            {"error": "LLM returned empty — retry or provide more context."},
            {"type": "error", "tool": tool_name, "agent": self.ROLE},
        )

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        # Show the FULL produced content in chat. Without this the tool returns only
        # metadata and the agent falls back to a "saved to memory" summary — the user
        # never sees the actual blog/copy. Meaning unchanged; just surfacing it.
        if self._primary_deliverable and len(self._primary_deliverable) > 200:
            deliverable = self._primary_deliverable.strip()
            if deliverable not in (base.get("output") or ""):
                base["output"] = deliverable
        if self._artifacts:
            base["artifacts"] = self._artifacts
            names = sorted({f["name"] for a in self._artifacts for f in a.get("files", [])})
            if names and not any(n in (base.get("output") or "") for n in names):
                base["output"] = (base.get("output") or "").rstrip() + "\n\n**Files:** " + ", ".join(names)
        return base
