"""
Several articles in one ask, written in the background and delivered one by one.

One researched 1,500-word article measured 149 seconds end to end - web research, the SERP
study, the draft, the human-touch pass. The director gives a specialist 150 seconds, so
"write 5 blogs" timed out before the first was done, and the parts that did finish were
worse: every article was written into the same writer, whose one `_primary_deliverable`
the last article overwrote, and whose one `_last_sources` the fabrication gate of one
article read while another article's research sat in it.

So each article gets its own writer instance (its own state, its own sources), runs
outside the chat request, and lands in the same chat thread the moment it is done, with
its file. The founder sees "1 of 5 ready" instead of a timeout.
"""

from __future__ import annotations

import threading

from app.core.logger import get_logger

log = get_logger(__name__)

#: Articles written at once. Each is several long model calls; running all five together
#: invites the provider's rate limit to fail all five instead of delaying one.
_CONCURRENCY = 2
_MAX_ARTICLES = 10


def _post(session_id: str | None, content: str, metadata: dict) -> None:
    if not session_id:
        return
    try:
        from app.repositories.chat_repository import ChatMessageRepository, ChatSessionRepository
        ChatMessageRepository().add(session_id, "assistant", content, metadata=metadata)
        ChatSessionRepository().touch(session_id)
    except Exception as e:
        log.warning(f"blog series: could not post to {session_id}: {e}")


def _write_one(company_id: str, node: dict, session_id: str | None, item: dict,
               shared: dict, index: int, total: int, base_task: str,
               gate: threading.Semaphore) -> None:
    topic = str(item.get("topic") or "").strip()
    with gate:
        try:
            from app.agents.registry import agent_for
            from app.agents.ceo.delegation_result import _harvest_artifacts
            writer = agent_for(company_id, node, depth=1)
            # This article's own brief. The whole series ask stays visible, so the writer
            # knows its siblings and does not write the same piece five times.
            writer._task = (f"{base_task}\n\nTHIS ARTICLE ({index} of {total}): {topic}"
                            if base_task else topic)
            # `is False` kept: "no research" is a setting, not an empty value.
            args = {"topic": topic, **{k: v for k, v in shared.items() if v or v is False}}
            if item.get("target_keyword"):
                args["target_keyword"] = item["target_keyword"]
            if item.get("audience"):
                args["audience"] = item["audience"]
            out = writer._write_blog_post(args)
            result = out[0] if isinstance(out, tuple) else out
        except Exception as e:
            log.warning(f"blog series: article {index} failed: {e}")
            result = {"error": str(e)[:200]}

    name = node.get("name") or "The writer"
    if not isinstance(result, dict) or not result.get("content"):
        why = (result or {}).get("error") if isinstance(result, dict) else ""
        _post(session_id,
              f"**Article {index} of {total} - {topic}** could not be written"
              + (f": {why}" if why else "") + ". Ask me to retry it.",
              {"blog_series": {"index": index, "total": total, "failed": True},
               "unprompted": True})
        return
    files = _harvest_artifacts({"artifacts": getattr(writer, "_artifacts", None) or []})
    head = f"**Article {index} of {total}** · {result.get('word_count') or '?'} words"
    notes = []
    if result.get("word_count_met") is False:
        notes.append(f"short of the {result.get('word_count_target')}-word target")
    if result.get("unsourced_claims"):
        notes.append("has unverified figures to replace before publishing: "
                     + ", ".join(str(c) for c in result["unsourced_claims"][:5]))
    q = result.get("quality") or {}
    if q.get("placeholders"):
        notes.append(f"{q['placeholders']} placeholder(s) need a real figure")
    body = head + ("\n\n_" + "; ".join(notes) + "_" if notes else "") + "\n\n" + result["content"]
    _post(session_id, body, {
        "blog_series": {"index": index, "total": total, "title": result.get("title")},
        "unprompted": True,
        "actions": [{"type": "deliverable_created", "agent": name,
                     "role": node.get("role"), "files": files}],
    })
    log.info(f"blog series: article {index}/{total} delivered ({result.get('word_count')}w)")


def start(company_id: str, node: dict, session_id: str | None, items: list[dict],
          shared: dict | None = None, base_task: str = "") -> dict:
    """Queue the series and return at once. Articles arrive in the chat as they finish."""
    items = [i for i in (items or []) if isinstance(i, dict) and str(i.get("topic") or "").strip()]
    items = items[:_MAX_ARTICLES]
    if not items:
        return {"success": False, "error": "no article topics given"}
    shared = {k: v for k, v in (shared or {}).items()
              if k in ("word_count", "tone", "destination", "external_research")}
    gate = threading.Semaphore(_CONCURRENCY)
    total = len(items)
    for n, item in enumerate(items, start=1):
        threading.Thread(target=_write_one, daemon=True,
                         args=(company_id, node, session_id, item, shared, n, total,
                               base_task, gate)).start()
    return {"success": True, "queued": total, "topics": [i["topic"] for i in items],
            "delivered_to_chat": bool(session_id)}
