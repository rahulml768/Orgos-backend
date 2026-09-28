"""How predictable copy is, measured locally - the thing AI detectors actually score.

No API and no key: GPT-2 (quantized ONNX, ~125 MB, downloaded once from Hugging Face)
runs on CPU and gives each sentence a perplexity - how surprised a language model is by
the words. Detectors such as ZeroGPT highlight the sentences a model finds easy to
predict: fluent, safe, evenly polished prose. Measured on NCA Excavating copy:

    their published posts (pass ZeroGPT)      median sentence perplexity 198 - 355
    our Gemini draft (ZeroGPT: 66.4% AI)      median sentence perplexity 104

`estimate` maps the median onto 0..100 through those points. It is a proxy calibrated on
a handful of scored pieces, not ZeroGPT's verdict - reported as "local estimate" and never
as a detector result. Its real use is relative: finding the paragraphs a detector will
flag, and telling whether a rewrite made one less predictable.
"""

from __future__ import annotations

import math
import re
import statistics
import threading
from functools import lru_cache

from app.core.logger import get_logger

log = get_logger(__name__)

_REPO = "Xenova/gpt2"
_MODEL_FILE = "onnx/decoder_model_quantized.onnx"
_MAX_TOKENS = 1000          # GPT-2 reads 1024 at most

#: The mapping's two anchors. At or below LOW the copy reads as fully machine-made; at
#: or above HIGH, as fully human. Log-linear between: run2's 104 lands at 66, matching
#: ZeroGPT's 66.4%, and NCA's own published 198 lands at 26.
LOW_PPL = 60.0
HIGH_PPL = 300.0

#: A paragraph whose median sentence sits under this is one a detector will highlight.
FLAG_PPL = 190.0

_lock = threading.Lock()
_model = None


def _load():
    """(session, tokenizer, input names), loaded once. Raises when unavailable."""
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                import onnxruntime as ort
                from huggingface_hub import hf_hub_download
                from tokenizers import Tokenizer
                sess = ort.InferenceSession(hf_hub_download(_REPO, _MODEL_FILE),
                                            providers=["CPUExecutionProvider"])
                tok = Tokenizer.from_file(hf_hub_download(_REPO, "tokenizer.json"))
                _model = (sess, tok, {i.name for i in sess.get_inputs()})
                log.info("predictability: GPT-2 scorer loaded")
    return _model


def available() -> bool:
    try:
        _load()
        return True
    except Exception as e:
        log.warning(f"predictability scorer unavailable: {e}")
        return False


@lru_cache(maxsize=2048)
def _perplexity(text: str) -> float | None:
    """Reuse deterministic sentence scores across candidate and final-copy checks.

    Keep this bounded; exceptions are not cached, so unavailable models can recover.
    """
    import numpy as np
    sess, tok, inputs = _load()
    ids = tok.encode(text).ids[:_MAX_TOKENS]
    if len(ids) < 3:
        return None
    feed = {"input_ids": np.array([ids], dtype=np.int64)}
    if "attention_mask" in inputs:
        feed["attention_mask"] = np.ones((1, len(ids)), dtype=np.int64)
    logits = sess.run(None, feed)[0][0]
    logits = logits - logits.max(-1, keepdims=True)
    logp = logits - np.log(np.exp(logits).sum(-1, keepdims=True))
    nll = -float(sum(logp[i, ids[i + 1]] for i in range(len(ids) - 1))) / (len(ids) - 1)
    return math.exp(nll)


def _plain(text: str) -> str:
    """Prose only: markdown marks and heading lines out, list markers off."""
    lines = []
    for line in (text or "").split("\n"):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        s = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", s)
        lines.append(s.replace("**", "").replace("__", ""))
    return "\n".join(lines)


def sentences(text: str) -> list[str]:
    out = []
    for line in _plain(text).split("\n"):
        out += [s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if len(s.split()) >= 5]
    return out


def sentence_perplexities(text: str) -> list[tuple[str, float]]:
    out = []
    for s in sentences(text):
        p = _perplexity(s)
        if p is not None:
            out.append((s, p))
    return out


def median_perplexity(text: str) -> float | None:
    ppls = [p for _, p in sentence_perplexities(text)]
    return statistics.median(ppls) if ppls else None


def to_estimate(median_ppl: float) -> int:
    span = math.log(HIGH_PPL / LOW_PPL)
    return int(round(max(0.0, min(1.0, math.log(HIGH_PPL / median_ppl) / span)) * 100))


def estimate(text: str) -> int:
    """0..100, higher = more predictable = more likely flagged. Raises when unavailable
    or when there is no prose to measure."""
    median = median_perplexity(text)
    if median is None:
        raise ValueError("no sentences to measure")
    return to_estimate(median)
