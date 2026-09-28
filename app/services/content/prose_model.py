"""The model that writes and rewrites long-form prose.

Tool calling and routing run on LLM_PROVIDER (gpt-oss-120b on Cerebras), which is
quick and reliable at JSON and tools. It is a poor writer of long prose: asked for an
article on tear-down projects for NCA Excavating, it produced a list of 40 "Action: ..."
bullets under question headings - a checklist, not an article, and 50% AI on a detector.
Every call that WRITES an article, or rewrites one whole, goes through here instead.

The chain is PROSE_LLM_PROVIDERS (comma-separated, tried in order), then the normal
routing if every one of them fails - so a missing key or an outage costs quality, never
the article.
"""

from __future__ import annotations

import os

from app.core.logger import get_logger

log = get_logger(__name__)

def _chain(name: str, default: str) -> list[str]:
    return [p.strip().lower() for p in os.getenv(name, default).split(",") if p.strip()]


#: DeepSeek before Cerebras: with Gemini out of credits, the NCA draft fell through to
#: gpt-oss and came back inventing local permit rules and an author the client's site
#: never names.
PROSE_PROVIDERS = _chain("PROSE_LLM_PROVIDERS", "gemini,deepseek,cerebras")


# Final evidence review has a separate chain from drafting. A fast draft model
# should not be the only judge of its own unsupported assumptions.
EDITOR_PROVIDERS = _chain("EDITOR_LLM_PROVIDERS", "grok,gemini,deepseek,cerebras")


def prose_complete(messages: list, *, temperature: float = 0.7,
                   max_tokens: int = 8000, reasoning_effort: str | None = None,
                   providers: list[str] | None = None) -> str:
    """The text of one completion from the first prose provider that answers; "" when
    none did. `reasoning_effort` only reaches providers that understand it."""
    # Lazy: the agent runtime imports this module's callers.
    from app.agents.ceo.agent import _llm_call
    for provider in (providers or PROSE_PROVIDERS):
        try:
            kwargs = {"messages": messages, "temperature": temperature,
                      "max_tokens": max_tokens}
            if reasoning_effort and provider == "cerebras":
                kwargs["reasoning_effort"] = reasoning_effort
            resp = _llm_call(True, provider_override=provider, **kwargs)
            out = (resp.choices[0].message.content or "").strip()
            if out:
                return out
            log.info(f"prose model {provider}: empty reply, trying the next")
        except Exception as e:
            log.info(f"prose model {provider} unavailable, trying the next: {e}")
    try:
        from app.agents.base import llm
        resp = llm(messages, None, temperature, max_tokens,
                   reasoning_effort=reasoning_effort)
        return (resp.choices[0].message.content or "").strip()
    except Exception as e:
        log.warning(f"prose model: every provider failed: {e}")
        return ""
