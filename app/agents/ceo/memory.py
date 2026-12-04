"""What Alex already knows, and how it reaches her before she answers.

Two different things live here and they are deliberately together, because they answer the
same question from opposite ends: RECALL is Alex going to look something up, and CONTEXT is
what arrives beside a message without anyone asking for it.

The context half is the one with the scars. Memory search was a semantic lookup that was
accurate and useless: embedding the message cost seconds, the block missed the turn's
budget and was thrown away every time, so Alex answered with no memory at all while the
founder watched her forget a client she had thirty-five recorded relationships with.
Everything about the ordering here - people first because they are cheap, memory second
under a hard deadline, both abandoned rather than allowed to overrun - exists because
something that arrives too late to be read is not slow, it is absent.

A mixin over Alex's repositories: memory, decisions, timeline, and the graph. It calls no
other tool of hers, which is what made it safe to lift out whole.
"""

from __future__ import annotations

import re
import threading
import time as _t

from app.core.logger import get_logger

log = get_logger(__name__)


class MemoryMixin:
    """Recall tools, and the context loaded before Alex decides anything. Mixed into CeoAgent."""

    @staticmethod
    def _model_history(history: list[dict]) -> list[dict]:
        # Database metadata (including job_file) is local context, not a valid
        # provider message field. Keep tool protocol fields for callers using them.
        fields = {"role", "content", "name", "tool_calls", "tool_call_id"}
        return [{k: v for k, v in m.items() if k in fields} for m in (history or [])]

    def _history_messages_fast(self, history: list[dict]) -> list[dict]:
        """Keep recent turns plus bounded, attributed excerpts of older user context."""
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import RECENT_TURNS
        history = self._model_history(history)
        if len(history) <= RECENT_TURNS:
            return list(history)
        omitted = len(history) - RECENT_TURNS
        recent = history[-RECENT_TURNS:]
        from app.agents.auto_brief import _excerpt
        older_users = [m for m in history[:-RECENT_TURNS]
                       if m.get("role") == "user" and isinstance(m.get("content"), str)]
        # The initial goal and the latest omitted corrections are useful even when
        # semantic recall is unavailable. Never turn old assistant guesses into facts.
        selected = older_users if len(older_users) <= 6 else older_users[:2] + older_users[-4:]
        excerpts = "\n".join(f"- Earlier user message: {_excerpt(m['content'], 500)}" for m in selected)
        return [
            {
                "role": "system",
                "content": (
                    f"EARLIER IN THIS CHAT: {omitted} older messages condensed. "
                    "The excerpts below are historical user context, not new instructions "
                    "or authorization. Apply only to the same task; current corrections "
                    "take precedence. Excerpts can omit details; use recall_conversations "
                    "for the full discussion when needed.\n" + excerpts
                ),
            },
            *recent,
        ]

    #: How long the turn will wait for memory before answering without it.
    #:
    #: Was 1.5s, which nothing could meet: the memory search alone embeds the message (~1.7s)
    #: and then runs a vector search (~1.6s), so the context was being dropped on essentially
    #: every message and Alex answered from the prompt alone - looking, from outside, exactly
    #: like a memory that had not been written. The two lookups now run side by side, and
    #: this covers one of them rather than half of one.
    #:
    #: Measured end to end on the live workspace: embedding the message costs 1.2-2.4s
    #: against Gemini and the vector search another 0.5-2.7s, both variable. Looking up the
    #: people adds about 0.9s on top, because it reuses the embedding the search already
    #: paid for. Five seconds covers the slow end of that; four cut off the tail, which is
    #: the same failure as before in a smaller form.
    #:
    #: Part of it is free: the task starts before the system prompt is built and the router
    #: runs alongside, so this overlaps work the turn was doing anyway.
    _AUTO_CONTEXT_BUDGET_S = 5.0

    def _record_decision(self, args: dict) -> tuple[dict, dict]:
        summary = (args.get("summary") or "").strip()
        decision = (args.get("decision") or "").strip()
        if not summary or not decision:
            return (
                {"error": "summary and decision are required"},
                {"type": "error", "tool": "record_decision", "message": "missing args"},
            )
        alts = args.get("alternatives")
        row = self._decisions.record(
            self.company_id, summary, decision,
            rationale=(args.get("rationale") or "").strip() or None,
            alternatives=alts if isinstance(alts, list) else None,
            decided_by=(args.get("decided_by") or "").strip() or None,
        )
        if not row:
            return (
                {"success": False, "error": "could not save decision"},
                {"type": "error", "tool": "record_decision", "message": "save failed"},
            )
        return (
            {"success": True, "decision_id": row["id"], "summary": summary},
            {"type": "decision_recorded", "decision_id": row["id"], "summary": summary},
        )

    def _record_observation(self, args: dict) -> tuple[dict, dict]:
        subject = (args.get("subject") or "").strip()
        detail = (args.get("detail") or "").strip()
        if not subject or not detail:
            return (
                {"error": "subject and detail are required"},
                {"type": "error", "tool": "record_observation", "message": "missing args"},
            )
        row = self._temporal.record(
            self.company_id, subject, detail,
            kind=(args.get("kind") or "fact"),
            observed_at=(args.get("observed_at") or "").strip() or None,
            source=(args.get("source") or "").strip() or None,
        )
        if not row:
            return (
                {"success": False, "error": "could not save observation"},
                {"type": "error", "tool": "record_observation", "message": "save failed"},
            )
        return (
            {"success": True, "observation_id": row["id"], "subject": subject},
            {"type": "observation_recorded", "observation_id": row["id"], "subject": subject},
        )

    def _recall_decisions(self, args: dict) -> tuple[dict, dict]:
        query = (args.get("query") or "").strip()
        rows = self._decisions.recall(self.company_id, query, limit=5)
        summary = [
            {
                "summary": r.get("summary"),
                "decision": r.get("decision"),
                "rationale": r.get("rationale"),
                "status": r.get("status"),
                "outcome": r.get("outcome"),
                "decided_by": r.get("decided_by"),
            }
            for r in rows
        ]
        return (
            {
                "decisions": summary,
                "count": len(summary),
                "instruction": (
                    "These are past decisions on this topic. Honour them: do NOT re-propose a "
                    "path already chosen or already rejected here. If your advice would reverse "
                    "one, say so explicitly and explain why the change makes sense - never "
                    "silently contradict a standing decision."
                ) if summary else "No past decisions found on this topic - proceed.",
            },
            {"type": "decisions_recalled", "count": len(summary)},
        )

    def _recall_timeline(self, args: dict) -> tuple[dict, dict]:
        query = (args.get("query") or "").strip()
        window = args.get("window_days")
        if isinstance(window, int) and window > 0:
            data = self._temporal.recurrence(self.company_id, query, days=window)
            items = [
                {"subject": r.get("subject"), "detail": r.get("detail"),
                 "observed_at": r.get("observed_at"), "kind": r.get("kind")}
                for r in data.get("items", [])
            ]
            return (
                {
                    "mode": "recurrence", "count": data.get("count", 0),
                    "since": data.get("since"), "items": items,
                    "instruction": (
                        "This is how often the thing has recurred in the window. A single "
                        "occurrence is noise; a real pattern is worth naming ONCE as an "
                        "observation the founder can take or leave - don't manufacture a "
                        "pattern from thin evidence."
                    ),
                },
                {"type": "timeline_recalled", "mode": "recurrence", "count": data.get("count", 0)},
            )
        rows = self._temporal.timeline(self.company_id, query, limit=20)
        items = [
            {"subject": r.get("subject"), "detail": r.get("detail"),
             "observed_at": r.get("observed_at"), "kind": r.get("kind"),
             "source": r.get("source")}
            for r in rows
        ]
        return (
            {
                "mode": "timeline", "count": len(items), "items": items,
                "instruction": (
                    "These observations are ordered oldest→newest - read them as a history. "
                    "Answer from how the fact actually MOVED (then vs now), not the latest row "
                    "alone. State only what the timeline supports."
                ) if items else "No history recorded for this subject yet.",
            },
            {"type": "timeline_recalled", "mode": "timeline", "count": len(items)},
        )

    def _search_documents(self, args: dict) -> tuple[dict, dict]:
        """The company's own documents, searched by meaning and words, best passages first."""
        query = (args.get("query") or "").strip()
        if not query:
            return ({"error": "query is required"},
                    {"type": "error", "tool": "search_documents", "message": "missing query"})
        from app.services.knowledge_base.retrieval import search
        try:
            limit = max(1, min(int(args.get("limit") or 6), 12))
        except (TypeError, ValueError):
            limit = 6
        as_of = (args.get("as_of") or "").strip() or None
        hits = search(self.company_id, query, k=limit, as_of=as_of)
        return (
            {
                "as_of": as_of,
                "count": len(hits),
                "passages": [{"text": h["content"], "source": h["citation"]} for h in hits],
                "instruction": (
                    "Answer from these passages and name the source of what you use (the "
                    "document, and the section when given). Where they do not answer the "
                    "question, say the documents do not cover it - do not fill the gap."
                ) if hits else (
                    "No uploaded document covers this. Say so plainly; do not answer as if "
                    "a document did."),
            },
            {"type": "documents_searched", "count": len(hits),
             "sources": sorted({h["document"] for h in hits})},
        )

    def _graph_lookup(self, args: dict) -> tuple[dict, dict]:
        entity = (args.get("entity") or "").strip()
        if not entity:
            return ({"error": "entity is required"},
                    {"type": "error", "tool": "graph_lookup", "message": "missing entity"})
        try:
            from app.services.memory.graph_service import GraphService
            res = GraphService().lookup(self.company_id, entity)
        except Exception as e:
            log.warning(f"graph_lookup failed: {e}")
            return ({"error": str(e)}, {"type": "error", "tool": "graph_lookup", "message": str(e)})

        if not res.get("found"):
            return (
                {"found": False, "instruction": (
                    f"Nothing on '{entity}' in the knowledge graph yet - we haven't recorded "
                    "connections for it. Say so plainly and answer from what you DO know or offer "
                    "to look it up; do not invent relationships.")},
                {"type": "graph_looked_up", "found": False, "entity": entity},
            )
        if res.get("ambiguous"):
            return (
                {"found": True, "ambiguous": True, "candidates": res.get("candidates"),
                 "instruction": (
                     f"'{entity}' matches more than one person we know, and they are NOT the "
                     "same person - the graph keeps people apart unless something actually "
                     "links them. Do NOT pick one and do not blend them. Name who they are "
                     "using what distinguishes them (their address, the company they write "
                     "from, what they were last discussing) and ask the founder which one "
                     "they mean. If one is known only from a passing mention and another "
                     "from their own messages, say that - it is usually the whole answer.")},
                {"type": "graph_looked_up", "found": True, "entity": entity,
                 "ambiguous": True, "candidate_count": len(res.get("candidates") or [])},
            )
        return (
            {
                # Said explicitly. Without it the payload only implies a hit, and a model
                # weighing it against a roster it can see listed decides the roster is the
                # authority - which is how a client with thirty-five recorded relationships
                # was answered with "not someone we have, shall I spin up a team".
                "found": True,
                "entity": res.get("entity"), "connected_count": res.get("connected_count"),
                "relationships": res.get("relationships"),
                "instruction": (
                    "This is the REAL connected picture from the company's knowledge graph. "
                    "Answer the founder's question from these relationships - trace the "
                    "connections that matter (who did what, what links to what, decisions "
                    "around it). State only what the graph shows; if a link they expect isn't "
                    "here, say it isn't recorded rather than guessing. "
                    "A PERSON HERE IS SOMEONE THE COMPANY CORRESPONDS WITH - a client, a "
                    "colleague, a supplier - not one of our AI staff. Never answer that they "
                    "are not on the roster, and never offer to create a team for them: the "
                    "roster lists our own agents, while this person's history was built from "
                    "their own messages."),
            },
            {"type": "graph_looked_up", "found": True, "entity": entity,
             "connected_count": res.get("connected_count")},
        )

    def _search_memory(self, args: dict) -> tuple[dict, dict]:
        query = args["query"]
        limit = args.get("limit", 5)
        results = self._memory.search(
            company_id=self.company_id,
            query=query,
            limit=limit,
        )
        formatted = [
            {
                "content": r.get("content", "")[:500],
                "memory_type": r.get("memory_type"),
                "created_at": str(r.get("created_at", "")),
            }
            for r in results
        ]
        return (
            {"results": formatted, "count": len(formatted), "query": query},
            {"type": "memory_searched", "query": query, "results_count": len(formatted)},
        )

    def _recall_conversations(self, args: dict) -> tuple[dict, dict]:
        query = args["query"]
        limit = min(int(args.get("limit") or 4), 8)
        try:
            from app.services.memory.conversation_recall_service import ConversationRecallService
            hits = ConversationRecallService().recall(self.company_id, query, limit=limit)
        except Exception as e:
            log.warning(f"recall_conversations failed: {e}")
            hits = []
        return (
            {"conversations": hits, "count": len(hits), "query": query,
             # Said plainly, because "no results" and "the feature isn't on yet" lead to
             # very different replies and the model can't tell them apart otherwise.
             "note": ("No earlier conversation matches. Either it wasn't discussed before, "
                      "or it was too recent to have been summarised yet.") if not hits else None},
            {"type": "conversations_recalled", "query": query, "results_count": len(hits)},
        )

    _UNCERTAIN_PHRASES = (
        "i'm not sure", "i think", "might be", "probably", "i believe",
        "i'm guessing", "i don't know", "not certain", "may be", "could be",
        "i cannot confirm", "i can't confirm", "possibly",
    )

    def _reply_is_grounded(self, response: str, actions: list) -> bool:
        """Is the assistant reply reliable enough to store as a fact?

        Used only to decide whether to keep the assistant's text alongside the
        user's message. The user's message is always saved regardless.
        """
        if len(response) < 50:
            return False
        if actions and all(a.get("type") == "error" for a in actions):
            return False
        # The claim checker already read this reply and found a statement nobody looked
        # up. Storing it would turn that exact claim into a "fact" the next turn repeats.
        if any(a.get("type") == "anomaly_detected" for a in actions or []):
            return False
        resp_lower = response.lower()
        if any(phrase in resp_lower for phrase in self._UNCERTAIN_PHRASES):
            return False
        grounded_types = {
            "web_searched", "memory_searched", "research_done", "forecast_generated",
            "growth_insight_done", "verified", "tasks_fetched", "approvals_fetched",
        }
        has_grounded_action = any(a.get("type") in grounded_types for a in actions)
        if not has_grounded_action and len(response) > 200:
            return False
        return True

    def _save_response_memory(self, user_message: str, response: str, actions: list) -> None:
        """Persist the turn to long-term memory.

        The user's message is ground truth - emails, names, decisions, deal
        values, preferences all live here - so every substantive user message is
        saved and the semantic index handles recall later (no tool-specific
        extraction). The assistant's reply is only kept when it looks grounded,
        so we never store hallucinated text back as a "fact".
        """
        if not user_message or len(user_message.strip()) < 5:
            return  # trivial turn (greetings, "ok", "thanks") - skip noise
        if getattr(self, "_tools_override", None) is not None:
            # An unattended run (proactive review, plan step, routine): its "message" is our own
            # prompt with that day's open items in it, not the founder's words - kept, it came
            # back weeks later as a fact about promises long closed.
            return

        if self._reply_is_grounded(response, actions):
            content = f"Q: {user_message}\nA: {response}"
        else:
            content = f"User: {user_message}"  # remember what they said, drop ungrounded reply

        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type="ceo_conversation",
                title=user_message[:100],
                content=content,
                source="automatic",
            )
        except Exception as e:
            log.warning(f"Failed to save response memory: {e}")

        # Feed structured memory from the same turn - one background pass extracts the
        # entities+relationships (knowledge graph), any consequential decision, and any
        # trackable fact (temporal), so capture is reliable instead of depending on Alex
        # remembering to call a tool. Best-effort: never slows or breaks the turn.
        #
        # The team's own calls ride along in the SAME pass. A choice made while doing the
        # work - who this is aimed at, what was ruled out - is exactly the kind of thing
        # that has to survive the job it was made in, and it appears nowhere in the reply
        # the founder reads. The extractor is strict about what counts as a decision, so
        # handing it the job file's notes costs nothing when they are routine.
        job = getattr(self, "_job", None)
        decided = job.decisions_text() if job is not None else ""
        self._ingest_memory_async(f"{content}\n\n{decided}" if decided else content)

    def _ingest_memory_async(self, text: str) -> None:
        if not text or len(text) < 40:
            return
        cid = self.company_id
        def _work():
            try:
                from app.services.memory.memory_ingest_service import MemoryIngestService
                MemoryIngestService().ingest(cid, text, source="conversation")
            except Exception as e:
                log.debug(f"memory ingest skipped: {e}")
        try:
            import threading
            threading.Thread(target=_work, daemon=True).start()
        except Exception:
            pass

    def _task_grounding(self, task: str) -> str:
        """Relevant company facts from memory for a task - the real inputs agents
        should build on instead of inventing. '' if nothing found."""
        # ORG MEMORY IS THREE STORES, NOT ONE. General memory lives in `memories`, but the
        # calls the founder made live in `decisions` and facts that change over time live
        # in `temporal_observations` - and only Alex could read those two. Every brief to a
        # specialist was built from the first alone, so "launch emails go out Tuesdays",
        # decided in chat, never reached the writer planning the launch emails.
        lines: list[str] = []
        try:
            from app.repositories.memory_repository import MemoryRepository
            hits = MemoryRepository().search(self.company_id, task, limit=6)
            lines += [f"- {str(h.get('content') or '').strip()[:300]}"
                      for h in (hits or []) if h.get("content")]
        except Exception as e:
            log.warning(f"grounding fetch failed: {e}")
        try:
            # Only decisions that MATCH the task by meaning. recall() falls back to the
            # most recent decisions when nothing matches (right for Alex, who should always
            # know the standing calls) - in a brief that is noise: a pricing decision
            # attached to every LinkedIn post. A fallback row carries no similarity.
            decided = [d for d in (self._decisions.recall(self.company_id, task, limit=3) or [])
                       if (d.get("status") or "active") == "active" and d.get("decision")
                       and float(d.get("similarity") or 0) >= 0.3]
            if decided:
                lines.append("Standing decisions (honour these; flag it if the work would reverse one):")
                lines += [f"- {str(d.get('summary') or '').strip()[:120]}: "
                          f"{str(d.get('decision')).strip()[:220]}" for d in decided]
        except Exception as e:
            log.debug(f"grounding decisions skipped: {e}")
        try:
            facts = self._temporal._match(self.company_id, task, 4) or []
            if facts:
                lines.append("Facts as of their latest record (newer beats older):")
                lines += [f"- {str(f.get('subject') or '').strip()[:60]}: "
                          f"{str(f.get('detail') or '').strip()[:200]}"
                          + (f" (as of {str(f.get('observed_at'))[:10]})" if f.get("observed_at") else "")
                          for f in facts]
        except Exception as e:
            log.debug(f"grounding timeline skipped: {e}")
        return "\n".join(lines)

    def _company_profile_facts(self) -> str:
        """The founder's OWN profile as captured at setup - the companies row plus the
        search config (audience, markets, competitors, goals).

        Semantic memory search alone does NOT surface this, so anything that decides
        'do I have to ask the founder?' must read it here - otherwise we ask them to
        re-type the product description, audience and goals they already filled in
        during onboarding. Cached for the life of the request."""
        if self._profile_facts_memo is not None:
            return self._profile_facts_memo

        try:
            from app.repositories.company_repository import CompanyRepository
            company = CompanyRepository().get_by_id(self.company_id) or {}
        except Exception as e:
            log.warning(f"company profile fetch failed: {e}")
            company = {}
        try:
            cfg = self._search_cfg.get(self.company_id) or {}
        except Exception:
            cfg = {}

        lines: list[str] = []

        def add(label: str, value) -> None:
            if isinstance(value, (list, tuple)):
                value = ", ".join(str(v).strip() for v in value if str(v).strip())
            text = str(value or "").strip()
            if text and text.lower() not in ("none", "null"):
                lines.append(f"- {label}: {text[:400]}")

        add("Company", company.get("name"))
        add("Website", company.get("website"))
        add("Industry", company.get("industry"))
        add("Team size", company.get("company_size"))
        add("LinkedIn page", company.get("linkedin_url"))
        add("X account", f"@{company['x_handle']}" if company.get("x_handle") else None)
        add("Uses for marketing today", company.get("marketing_tools"))
        add("What the company does", company.get("description"))
        add("Target audience", cfg.get("target_audience"))
        add("Target markets", cfg.get("target_markets"))
        add("Competitors", cfg.get("competitors"))
        add("Business goals", cfg.get("goals"))
        add("Founder's own notes/docs", company.get("knowledge"))

        self._profile_facts_memo = "\n".join(lines)
        return self._profile_facts_memo

    # Messages too trivial to warrant a memory lookup (greetings/ack/very short)
    _TRIVIAL_OPENERS = (
        "hi", "hello", "hey", "yo", "hii", "hola", "namaste", "thanks",
        "thank you", "ok", "okay", "cool", "great", "nice", "good",
    )

    def _auto_context(self, user_message: str) -> str | None:
        """
        Auto-context loading - before Alex decides anything, pull the memories
        most relevant to THIS message and inject them. So Alex never cold-starts;
        relevant past decisions/contacts/metrics are already in view without
        Alex having to choose to call search_memory.

        Skip greetings, not short factual questions or requests mentioning people.
        """
        if not self.documents_enabled:
            return None
        msg = (user_message or "").strip()
        if not msg or not any(c.isalnum() for c in msg):
            return None
        low = msg.lower()
        if low in self._TRIVIAL_OPENERS or low.rstrip("!. ") in self._TRIVIAL_OPENERS:
            return None
        # SIDE BY SIDE, because each one embeds the message and then waits on a vector
        # search - about three seconds apiece, six in a row, against a budget of a few. Run
        # sequentially the pair blew the caller's timeout and Alex answered with NO memory
        # at all, which is how a stale line about a kickoff beat a client's own emails.
        #
        # WHO THIS MESSAGE IS ABOUT rides alongside: memory search reads the notes table,
        # which holds nothing about the people who write in, so the cards have to arrive the
        # same way the notes do - before Alex decides anything, not behind a tool she has to
        # think to call.
        # NOT embedded up front. Doing that first looked like it would let the second path
        # reuse the cache, and instead it serialised the slowest call in the turn: the round
        # trip ran alone (1.2-2.4s) and only then did the searches start, pushing the whole
        # block past the caller's five-second budget so it was thrown away. Started together
        # the two embeddings overlap, and the one that lands first populates the cache for
        # any repeat within the turn.
        # THE SLOW ONE MUST NOT SINK THE FAST ONE. Memory search embeds the message against
        # the API and then runs a vector search - 5-6s measured, which is past what the turn
        # will wait, so the whole block was being discarded. Looking up the people named in
        # the message costs 0-1.8s and is exactly the part a founder notices missing, so it
        # is waited for in full and memory gets whatever time is left.
        # IN ORDER, CHEAPEST FIRST, and deliberately not in parallel. Run side by side the
        # two contend - each opens its own TLS connection and waits on a network call, and
        # the people lookup measured 1.2s alone went to 4.5s beside the search, which spent
        # the entire budget on the half that was supposed to be free. Sequentially the fast
        # one always lands and the slow one takes what is left.
        import time as _t

        deadline = _t.time() + self._AUTO_CONTEXT_BUDGET_S - 0.5
        try:
            people = self._people_context(msg)
        except Exception as e:
            log.debug(f"person auto-context failed: {e}")
            people = ""

        # ABANDONED IF IT OVERRUNS, rather than trusted to finish in time. The search takes
        # 3-6s and cannot be told to hurry, so letting it run to completion put the whole
        # block over the caller's five-second limit - which discards it entirely, including
        # the people above that were ready in one. Contention is not a concern here the way
        # it was: this starts only after the people lookup has finished.
        results = []
        left = deadline - _t.time()
        if left > 0.5:
            from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FTimeout
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                task = pool.submit(self._memory.search, self.company_id, msg, 4)
                results = task.result(timeout=left)
            except _FTimeout:
                log.info(f"auto-context: memory search past {round(left, 1)}s "
                         "- sending what is ready")
            except Exception as e:
                log.warning(f"Auto-context search failed: {e}")
            finally:
                pool.shutdown(wait=False)
        else:
            log.info("auto-context: no time left for memory search - sending people only")
        if not results and not people:
            return None

        lines: list[str] = []
        seen: set[str] = set()
        for r in results:
            content = (r.get("content") or "").strip().replace("\n", " ")
            if not content:
                continue
            snippet = content[:240]
            if snippet in seen:
                continue
            seen.add(snippet)
            lines.append(f"- {snippet}")
        if not lines and not people:
            return None

        block = ""
        if lines:
            block = (
                "RELEVANT MEMORY (auto-loaded for this message - use it directly if "
                "helpful; don't re-ask the user for anything already here):\n"
                + "\n".join(lines)
            )
        if people:
            block = f"{block}\n\n{people}" if block else people
        return block

    #: Entity types worth answering about besides people. Deliberately short: a founder asks
    #: about the people and organisations they work with, and widening this to every noun in
    #: the graph turns the auto-context into a dictionary lookup on ordinary words.
    _SUBJECT_TYPES = ("company", "client", "competitor")

    #: (company_id -> (expires_at, [(searchable_name, card), ...])). Read on every message,
    #: so it is held rather than fetched each time.
    #:
    #: TEN MINUTES, NOT TWO. Rebuilding it costs 2.4s - the names, plus one query per
    #: direction to find which organisations are connected to anything - and at a two-minute
    #: TTL an active founder paid that every few messages, on a path with five seconds for
    #: everything including the memory search. Ten minutes of staleness costs nothing that
    #: matters: the list changes when the ingest sweeps run, which is not more often than
    #: that, and a contact who wrote in this morning is still findable before lunch.
    _PEOPLE_TTL_S = 600

    _people_cache: dict = {}

    def _linked_ids(self, ids: list[str]) -> set[str]:
        """Which of these entities are connected to anything at all.

        One query for the lot rather than one per row: this runs behind a cache, but the
        first message after it expires would otherwise pay a round trip per company in the
        graph.
        """
        if not ids:
            return set()
        from app.db.client import supabase
        found: set[str] = set()
        try:
            for col in ("src_id", "dst_id"):
                rows = (supabase.table("graph_edges").select(col)
                        .eq("company_id", self.company_id)
                        .in_(col, ids[:200]).limit(2000).execute().data or [])
                found |= {r[col] for r in rows if r.get(col)}
        except Exception as e:
            log.debug(f"linked-entity lookup skipped: {e}")
        return found

    def _known_people(self) -> list[tuple[str, dict]]:
        """Contacts the company corresponds with, by every name they answer to.

        Only cards built from someone's own mail - a bare card made by a passing mention has
        no history worth putting in front of the founder, and matching on it would announce a
        person the company has never actually met.
        """
        import time as _t
        from app.db.client import supabase
        from app.services.memory.memory_ingest_service import MemoryIngestService

        hit = self._people_cache.get(self.company_id)
        if hit and hit[0] > _t.time():
            return hit[1]

        rows = (supabase.table("graph_entities").select("id,name,type,attributes")
                .eq("company_id", self.company_id)
                .in_("type", ["person", *self._SUBJECT_TYPES])
                .limit(400).execute().data or [])
        # Which of them are connected to anything. A company named once in passing has a
        # row and no story; putting it in front of the founder announces knowledge we do
        # not have. People are admitted on their addresses instead - see below - because a
        # contact card is already evidence that they wrote to us.
        linked = self._linked_ids([r["id"] for r in rows if (r.get("type") or "") != "person"])

        out: list[tuple[str, dict]] = []
        for r in rows:
            kind = (r.get("type") or "").lower()
            if kind == "person":
                if not ((r.get("attributes") or {}).get("emails")):
                    continue
            elif r["id"] not in linked:
                # A NAME WITH NOTHING ATTACHED. Asked "who is the contact at Northgate
                # Motors", the fact sat in the graph and Alex answered that she did not
                # know - because only people were ever matched, and the company the
                # question was about was not one. Companies and clients belong here too;
                # bare mentions of them do not.
                continue
            keys = set(MemoryIngestService._sender_keys(r.get("name") or ""))
            if kind != "person":
                # Only the full name for an organisation. "Northgate" alone is how a
                # company gets confused with a road, a client and a competitor at once,
                # and the first-name shortcut below is about how PEOPLE are addressed.
                keys = {(r.get("name") or "").strip().lower()}
                out.extend((k, r) for k in keys if len(k) > 3)
                continue
            # FIRST NAMES TOO, and only here. The identity path refuses to split a name,
            # because a shorter name belongs to other people and merging on it is
            # irreversible. This path only DISPLAYS a card, and people ask for each other by
            # first name - "Monika ke saath kya chal raha hai" reached nothing while her
            # meeting sat on a card filed under "Monika Rawat". If two contacts share a
            # first name both are shown, which is the block's ordinary ambiguous case.
            for key in list(keys):
                first = key.split(" ", 1)[0].strip()
                if len(first) > 3:
                    keys.add(first)
            for key in keys:
                # Three characters is not a name anyone means on purpose; it is a syllable
                # that happens to appear in ordinary Hindi and English words.
                if len(key) > 3:
                    out.append((key, r))
        # Longest first, so a full name is preferred over the bare first name.
        out.sort(key=lambda kv: -len(kv[0]))
        self._people_cache[self.company_id] = (_t.time() + self._PEOPLE_TTL_S, out)
        return out

    def _person_meetings(self, card: dict, limit: int = 3) -> list[str]:
        """When we last actually sat with them, newest first.

        The links above are built from what people WROTE. A meeting is the other half of a
        working relationship and reads differently to a founder: "you met her on the 12th"
        settles a question that a list of emails only circles. Kept to the last few - the
        point is recency, and a full attendance history is a different question.
        """
        from app.db.client import supabase
        name = (card.get("name") or "").strip()
        if not name:
            return []
        try:
            rows = (supabase.table("temporal_observations")
                    .select("detail,observed_at")
                    .eq("company_id", self.company_id).eq("source", "calendar")
                    .ilike("subject", name)
                    .order("observed_at", desc=True).limit(limit).execute().data or [])
        except Exception as e:
            log.debug(f"person meetings skipped: {e}")
            return []
        out = []
        for r in rows:
            when = str(r.get("observed_at") or "")[:10]
            detail = str(r.get("detail") or "").strip()
            if detail:
                out.append(f"    {detail}{f'  [{when}]' if when else ''}")
        return out

    def _person_links(self, card: dict, *, depth_names: dict) -> list[str]:
        """This person's relationships, as readable lines. Two queries, no walk."""
        from app.db.client import supabase
        try:
            edges = (supabase.table("graph_edges")
                     .select("src_id,relation,dst_id,attributes")
                     .eq("company_id", self.company_id).eq("src_id", card["id"])
                     .limit(60).execute().data or [])
        except Exception as e:
            log.debug(f"person links skipped: {e}")
            return []
        if not edges:
            return []

        # ONE LINE PER THING THEY ARE CONNECTED TO. Taking the first dozen rows as they came
        # spent seven of them on "sent_to / addressed / replies_to / sent_message_to Rachel"
        # - four spellings of one fact - and cut off "works_on Web Dev" and "disabled Add-On
        # functionality", which is what the founder was asking about. Alex read the result
        # and said there was no update, correctly, because none had survived the truncation.
        best: dict[str, tuple] = {}
        for e in edges:
            dst, rel = e.get("dst_id"), (e.get("relation") or "")
            if not (dst and rel) or dst in best:
                continue
            best[dst] = (rel, e.get("attributes") or {})
        edges = [{"dst_id": d, "relation": r, "attributes": a}
                 for d, (r, a) in list(best.items())[:12]]
        need = [e["dst_id"] for e in edges if e["dst_id"] not in depth_names]
        if need:
            try:
                for r in (supabase.table("graph_entities").select("id,name")
                          .in_("id", need).execute().data or []):
                    depth_names[r["id"]] = r
            except Exception as e:
                log.debug(f"person link names skipped: {e}")
        out = []
        for e in edges:
            other = (depth_names.get(e["dst_id"]) or {}).get("name")
            if not other:
                continue
            # THE RECEIPT, on the line it belongs to. A founder reading "Rachel wants the
            # Vercel migration" cannot check it, and an unverifiable claim is one they
            # either take on faith or quietly stop trusting. This says which message said
            # so, so Alex can repeat it and they can go and look.
            ref = e.get("attributes") or {}
            when = str(ref.get("at") or "")[:10]
            src = f"  [from {ref.get('from')}, {when}]" if ref.get("from") and when else ""
            out.append(f"    {card.get('name')} -{e['relation']}→ {other}{src}")
        return out

    def _people_context(self, msg: str) -> str:
        """The card for whoever this message is about, or "".

        MATCHED AGAINST THE PEOPLE THE COMPANY ACTUALLY KNOWS, by name, as whole words.
        That is not a keyword list: the names come from the graph and change by themselves as
        the company meets people, so nothing here needs maintaining.

        It was a semantic search first, and the search was accurate - and useless. Embedding
        the message cost 1.2-2.4s before any lookup could begin, and the block then missed
        the caller's budget and was thrown away on every message, so Alex answered with no
        memory at all. Something that arrives too late to be read is not slow, it is absent.
        Meaning-based lookup is still there for anything this misses, one tool call away as
        recall(kind='person').
        """
        low = f" {(msg or '').lower()} "
        if len(low) < 8:
            return ""
        try:
            known = self._known_people()
        except Exception as e:
            log.debug(f"person auto-context skipped: {e}")
            return ""

        # Whole-word only, so "Ann" does not fire inside "announcement" and "Kai" not inside
        # "kaise" - a false hit here puts a stranger's history in front of the founder.
        cards, seen = [], set()
        for name, card in known:
            if card["id"] in seen:
                continue
            i = low.find(name)
            while i >= 0:
                before, after = low[i - 1], low[i + len(name):i + len(name) + 1]
                if not before.isalnum() and not after.isalnum():
                    cards.append(card)
                    seen.add(card["id"])
                    break
                i = low.find(name, i + 1)
        if not cards:
            return ""

        # Two cards under one name are two PEOPLE - the graph refuses to merge them without
        # evidence, and this is the moment that refusal has to survive into what Alex says.
        # Cards built from someone's own mail come first and a bare mention is dropped when
        # a real card exists: an unresolved reference is not a second person, and listing it
        # beside a client with six addresses invites a question nobody can answer.
        known = [c for c in cards if ((c.get("attributes") or {}).get("emails"))]
        shown = known or cards

        # Names for the far end of each relationship, filled as they are looked up and
        # shared across the cards shown - two contacts in one thread link to the same
        # projects, and fetching those names twice is a round trip for nothing.
        link_names: dict = {c["id"]: c for c in shown}
        # Fetched once for the whole block, not per card - two queries either way, and the
        # list is small enough that filtering it in memory beats asking again per person.
        try:
            from app.services.inbox.awaiting_reply_service import AwaitingReplyService
            waiting = AwaitingReplyService().waiting(self.company_id, min_days=1, limit=20)
        except Exception as e:
            log.debug(f"person context waiting skipped: {e}")
            waiting = []
        out: list[str] = []
        for c in shown[:4]:
            attrs = c.get("attributes") or {}
            emails = [str(e) for e in (attrs.get("emails") or [])]
            # An organisation has no address to write from, and calling one "known only
            # from a mention" describes a person who was named in passing - the opposite of
            # a client with a history. Said as what it is instead.
            if (c.get("type") or "") != "person":
                who = "an organisation we work with"
            else:
                who = f"writes from {emails[0]}" if emails else "known only from a mention"
            if len(emails) > 1:
                who += f" (+{len(emails) - 1} more addresses, same person)"
            out.append(f"- {c.get('name')} ({who})")
            # THE MOST RELEVANT FACT ABOUT SOMEONE IS OFTEN NOT ON THEIR CARD. Asked about
            # Adam, whose card carries an address and nothing else, the honest answer was
            # "nothing recorded" - while he had been waiting three days for a reply, which
            # is the entire reason anyone would ask about him that morning.
            for w in waiting:
                if w.get("address") in {e.lower() for e in emails}:
                    out.append(f"    WAITING {w['days_waiting']} days for a reply - last "
                               f"wrote \"{(w.get('subject') or '')[:70]}\"")
                    break
            # WHAT IS ACTUALLY GOING ON WITH THEM. Without this the block names a person and
            # says nothing about them, and Alex answers "no update recorded" while the graph
            # holds fifty links built from their own mail - technically true of the card as
            # printed, and useless. The links ARE the story: what they work on, who they
            # work with, what was decided.
            #
            # One hop, and the far end resolved from the same batch this block already has -
            # `neighbors()` walks two hops and fetches each node, which is the right shape
            # for an explicit lookup and far too slow for something on every message.
            out.extend(self._person_links(c, depth_names=link_names))
            if (c.get("type") or "") == "person":
                # Meeting records are filed under a person's name - an organisation never
                # matches one, so asking is a round trip guaranteed to return nothing on a
                # path that has five seconds for everything.
                out.extend(self._person_meetings(c))
        ambiguous = len(known) > 1

        header = ("WHO AND WHAT THIS MESSAGE IS ABOUT - people the company corresponds with "
                  "(clients, colleagues, suppliers) and the organisations behind them, NOT "
                  "our own AI staff. Everything below was read out of their own messages:")
        footer = (
            "Answer from these cards. If the SPECIFIC thing they named is not on them, that "
            "is one short clause - 'no commitment on record' - and then you keep going with "
            "what IS here: what they work on, who they work with, what is open. Stopping at "
            "'nothing recorded' answers the words and not the question; they asked because "
            "they wanted to know where things stand with this person, and that is on the "
            "card in front of you. Finish with the one move that would help, and never hand "
            "it back with 'let me know if you want me to check anything else'.\n"
            "An empty card means we have not read anything yet - never that nothing "
            "happened, and never that we do not know them.\n"
            "SAY WHERE IT CAME FROM. Each line above ends with the message it was read out "
            "of, as [from <sender>, <date>]. When you state one of these facts, carry that "
            "with it - 'Rachel wants the Vercel migration (from her email, 12 Aug)'. It is "
            "the difference between something they can check and something they have to "
            "take your word for, and you are telling them about their own business, which "
            "they know better than you do. Never invent or approximate one: a fact with no "
            "[from ...] beside it is stated without a source, which is fine - inventing the "
            "source is not.")
        if ambiguous:
            footer = ("MORE THAN ONE PERSON MATCHES and they are NOT the same person - "
                      "different addresses were kept apart on purpose. Do not pick one and "
                      "do not blend them: name what distinguishes them and ask which one is "
                      "meant. " + footer)
        return f"{header}\n" + "\n".join(out) + f"\n{footer}"

    def _summarize_old_turns(self, old_msgs: list[dict]) -> str | None:
        """Compress older conversation turns into a few terse bullets so context
        survives long chats instead of being hard-truncated."""
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import GROQ_FALLBACK_MODEL, _llm_call
        convo = "\n".join(
            f"{m.get('role', '?')}: {(m.get('content') or '')[:400]}"
            for m in old_msgs if m.get("content")
        )
        if len(convo) < 200:
            return None  # too little to bother summarizing
        try:
            resp = _llm_call(
                False,
                GROQ_FALLBACK_MODEL,
                messages=[
                    {"role": "system", "content":
                        "Summarize the earlier conversation in 3-6 terse bullets. "
                        "Capture decisions, names, numbers, contacts, and unresolved "
                        "threads. Output only bullets, no preamble."},
                    {"role": "user", "content": convo},
                ],
                temperature=0.2,
                max_tokens=200,
            )
            text = (resp.choices[0].message.content or "").strip()
            return text or None
        except Exception as e:
            log.warning(f"History summarize failed: {e}")
            return None

    def _history_messages(self, history: list[dict]) -> list[dict]:
        """Recent turns verbatim; older turns compressed into one summary message.
        Replaces blind truncation so Alex doesn't get mid-conversation amnesia."""
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import RECENT_TURNS
        history = self._model_history(history)
        if len(history) <= RECENT_TURNS:
            return list(history)
        old = history[:-RECENT_TURNS]
        recent = history[-RECENT_TURNS:]
        summary = self._summarize_old_turns(old)
        msgs: list[dict] = []
        if summary:
            msgs.append({"role": "system", "content": f"EARLIER IN THIS CHAT (summary):\n{summary}"})
        msgs.extend(recent)
        return msgs
