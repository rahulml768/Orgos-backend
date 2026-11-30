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

#: Articles, and the rewrite of what a detector flags in them. Scored on ZeroGPT from one
#: captured NCA brief, DeepSeek drafts came back at 38-82% and gpt-oss on Cerebras at
#: 88-90%, at either temperature. Gemini is next in line, not yet measured.
ARTICLE_PROVIDERS = _chain("ARTICLE_LLM_PROVIDERS", "deepseek,gemini,cerebras")


# Final evidence review has a separate chain from drafting. A fast draft model
# should not be the only judge of its own unsupported assumptions.
#
# gpt-oss on Cerebras first. On two finished articles it found what a Gemini 4 model found -
# an invented security claim - and more (a keyword forced into a sentence), at 2 seconds and
# $0.002 a read against 18 seconds and $0.028. The sense check, the audit and the coach run
# here, up to four times an article; the writing and the revisions stay on ARTICLE_PROVIDERS.
EDITOR_PROVIDERS = _chain("EDITOR_LLM_PROVIDERS", "cerebras,gemini,deepseek")

#: Short copy a person reads - social posts, emails, ad copy - and the rewrites that put new words
#: in it. Measured on one brief each, gpt-oss wrote one 860-character paragraph per post and gave the
#: product features the site never names (an automatic re-plan on scope change, a stride sensor);
#: a Gemini 4 model kept to the site's facts and wrote posts a person would read. Empty: the normal
#: routing writes them. The checks around the copy stay on the normal routing either way - the draft
#: was an eighth of the cost and the checks the rest. An entry may name a model: "gemini:<model>".
#: Gemini 4 Hydrogen by default wherever a Gemini key is set: left empty, a transition post came back
#: on gpt-oss telling the story backwards ("back to the core platform") under invented conversion
#: figures, where the same brief read by a stronger writer kept to what the founder said.
from app.core.config import GEMINI_API_KEY as _GEMINI_KEY  # noqa: E402

COPY_PROVIDERS = _chain("COPY_LLM_PROVIDERS", "gemini:gemini-4-hydrogen" if _GEMINI_KEY else "")

#: The first draft of a piece, when it should come from a stronger model than the rewrites around
#: it: the draft decides what a post says, and the rewrites only fix it. Empty: COPY_PROVIDERS.
DRAFT_PROVIDERS = _chain("DRAFT_LLM_PROVIDERS", "")

#: The most a cut-off answer is retried with. DeepSeek V4 thinks inside the budget it
#: answers from: an Alamo article asked for 16,000 tokens stopped at "...before anything
#: is scheduled," and its coach's JSON lost its closing brace.
_RETRY_MAX_TOKENS = 32000


def prose_complete(messages: list, *, temperature: float = 0.7,
                   max_tokens: int = 8000, reasoning_effort: str | None = None,
                   providers: list[str] | None = None, thinking: bool = True) -> str:
    """The text of one completion from the first prose provider that answers; "" when
    none did. An answer that stopped at the token limit is not an answer: it is asked
    for once more with twice the budget, then the next provider is tried.
    `reasoning_effort` only reaches providers that understand it; thinking=False (long
    prose: an article, a whole revision) turns DeepSeek's deliberation off."""
    # Lazy: the agent runtime imports this module's callers.
    from app.agents.ceo.agent import _llm_call
    for entry in (providers or PROSE_PROVIDERS):
        provider, _, model = entry.partition(":")
        budgets = [max_tokens] + ([min(max_tokens * 2, _RETRY_MAX_TOKENS)]
                                  if max_tokens < _RETRY_MAX_TOKENS else [])
        for budget in budgets:
            try:
                kwargs = {"messages": messages, "temperature": temperature,
                          "max_tokens": budget}
                # A named Gemini model is one that thinks; it takes the effort as Cerebras does.
                if reasoning_effort and (provider == "cerebras" or (provider == "gemini" and model)):
                    kwargs["reasoning_effort"] = reasoning_effort
                if not thinking and provider == "deepseek":
                    kwargs["thinking"] = False
                # The same ask of a Gemini model that thinks: an article's ten calls spent 40,000 of
                # their 55,000 output tokens deliberating, over half of what the article cost. At
                # "low" a revision still thought for 1,800 tokens; "minimal" is refused by Gemini 4
                # with a 400, which stands the whole client aside for a minute.
                if not thinking and provider == "gemini" and model and not reasoning_effort:
                    kwargs["reasoning_effort"] = "none"
                if model:
                    kwargs["model_override"] = model
                resp = _llm_call(True, provider_override=provider, **kwargs)
                choice = resp.choices[0]
                out = (choice.message.content or "").strip()
            except Exception as e:
                log.info(f"prose model {provider} unavailable, trying the next: {e}")
                break
            if getattr(choice, "finish_reason", "stop") == "length":
                log.info(f"prose model {provider}: cut off at {budget} tokens")
                continue
            if out:
                return out
            log.info(f"prose model {provider}: empty reply, trying the next")
            break
    try:
        from app.agents.base import llm
        resp = llm(messages, None, temperature, max_tokens,
                   reasoning_effort=reasoning_effort)
        return (resp.choices[0].message.content or "").strip()
    except Exception as e:
        log.warning(f"prose model: every provider failed: {e}")
        return ""
