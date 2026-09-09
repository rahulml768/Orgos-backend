"""Send every Groq call to Cerebras for the duration of a test run.

A HARNESS SUBSTITUTION, not a product change - and worth naming, because it means the run
is not testing the provider routing the product actually ships with. Groq serves the cheap
"fast path" sub-calls (intent routing, memory ingest, small judgements) and its free tier
is capped at 200k tokens a day, which one pass of this test exhausts. Past that point the
numbers measure the rate limit rather than the behaviour under test.

Both clients expose the same `.chat.completions.create`, and both are pointed at the same
gpt-oss-120b, so the swap changes who serves the call and not which model answers.
"""
from app.core import cerebras_client, groq_client


def install() -> None:
    import app.agents.ceo.agent as ceo

    # 1. The explicit `_llm_call(False, GROQ_MODEL, ...)` sites.
    real = ceo._llm_call

    def routed(use_gemini, model_override=None, **kw):
        # The model can arrive EITHER positionally or as `model=` - intent_router uses the
        # keyword form, which the first version of this shim missed entirely, so its Groq
        # fast path kept going straight to the rate-limited provider.
        # grok_fast=True is a second door to the same rate-limited provider: it picks Groq
        # inside _llm_call regardless of the model argument, so it has to be closed too.
        if kw.pop("grok_fast", False):
            kw.pop("model", None)
            return real(True, None, **kw)
        named = kw.get("model")
        if not use_gemini and "gpt-oss" in f"{model_override}{named}":
            kw.pop("model", None)
            return real(True, None, **kw)      # primary provider = cerebras
        return real(use_gemini, model_override, **kw)

    ceo._llm_call = routed
    for mod in ("app.agents.intent_router", "app.services.rule_extraction",
                "app.services.scheduling_reply_service", "app.services.travel_ingest_service",
                "app.services.inbox_judge_service"):
        try:
            import importlib
            m = importlib.import_module(mod)
            if hasattr(m, "_llm_call"):
                m._llm_call = routed
        except Exception:
            pass

    # 2. The direct `get_groq()` callers (graph/memory ingest, learning, recall).
    #    Cerebras rejects Groq's "openai/" model prefix, so it is stripped on the way in.
    cere = cerebras_client.get_cerebras()

    class _Completions:
        def create(self, **kw):
            # ALWAYS the Cerebras model. Callers still pass Groq llama names
            # (chat titles used llama-3.3-70b-versatile) and Cerebras 404s them.
            from app.core.cerebras_client import CEREBRAS_MODEL
            kw["model"] = CEREBRAS_MODEL
            kw.pop("response_format", None)      # cerebras rejects it on this model
            # Room to think AND answer. gpt-oss-120b spends max_tokens reasoning before it
            # writes, so a budget sized for a non-reasoning model comes back empty with
            # finish=length - the same floor `_llm_call` applies for the same reason.
            kw["max_tokens"] = max(int(kw.get("max_tokens") or 0), 2000)
            return cere.chat.completions.create(**kw)

    class _Chat:
        completions = _Completions()

    class _Shim:
        chat = _Chat()

    groq_client.get_groq = lambda: _Shim()
    for mod in ("app.services.learning_service", "app.services.graph_service",
                "app.services.conversation_recall_service",
                "app.services.memory_ingest_service"):
        try:
            import importlib
            m = importlib.import_module(mod)
            if hasattr(m, "get_groq"):
                m.get_groq = lambda: _Shim()
        except Exception:
            pass
