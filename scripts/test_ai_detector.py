"""
Check that the configured AI detector actually works, and score real copy with it.

Why this exists: if AI_DETECTOR_API_KEY is missing or wrong, ContentQuality.ai_score()
catches the error and silently falls back to the internal heuristic - which is known to
under-report badly (it scored 8/100 on a draft ZeroGPT called 70.5% AI). You'd get a
number that looks fine and means nothing. Run this first so you KNOW the detector is live.

    # verify the key works
    python scripts/test_ai_detector.py --text "Some copy to score."

    # score a real draft and compare detector vs heuristic
    python scripts/test_ai_detector.py --file output/content.md

Exit code 0 = detector answered. 2 = not configured / key rejected.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

# Runnable from anywhere - it failed with "No module named 'app'" unless PYTHONPATH was
# set, which is exactly the moment someone just wants to know if their key works.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(pathlib.Path(__file__).resolve().parents[1] / ".env")

from app.core.config import AI_DETECTOR_API_KEY, AI_DETECTOR_PROVIDER  # noqa: E402
from app.services.content.ai_detector import (  # noqa: E402
    _PROVIDERS, detect_ai_breakdown, detector_enabled,
)
from app.services.content.content_quality import AI_MAXIMUM, AI_TARGET, ai_likeness  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="text to score")
    src.add_argument("--file", help="file to score (e.g. the published content.md)")
    args = ap.parse_args()

    text = pathlib.Path(args.file).read_text(encoding="utf-8") if args.file else args.text

    print(f"provider : {AI_DETECTOR_PROVIDER or '(unset)'}")
    print(f"key      : {'set (' + str(len(AI_DETECTOR_API_KEY)) + ' chars)' if AI_DETECTOR_API_KEY else '(unset)'}")
    print(f"known    : {', '.join(sorted(_PROVIDERS))}")
    print()

    if not detector_enabled():
        print("NOT CONFIGURED -> every score falls back to the heuristic, and polish() will")
        print("report ai_score_verified=false / passed=false (by design - a proxy can't certify).")
        print("Set AI_DETECTOR_PROVIDER + AI_DETECTOR_API_KEY in .env.")
        return 2

    heur = ai_likeness(text)
    try:
        result = detect_ai_breakdown(text)
    except Exception as e:
        print(f"DETECTOR CALL FAILED: {type(e).__name__}: {e}")
        print("\nThe key is set but the provider rejected it (wrong key, not subscribed,")
        print("or quota exhausted). In the app this fails silently back to the heuristic.")
        return 2

    real, worst, sections = result["score"], result["worst"], result["sections"]
    words = len(text.split())
    print(f"words scored      : {words}")
    print(f"heuristic (proxy) : {heur}")
    print(f"{AI_DETECTOR_PROVIDER} (real)   : {real}")
    print(f"gap               : {real - heur:+d}  <- how far the proxy was off")
    if len(sections) > 1:
        print(f"\nscored in {len(sections)} sections:")
        for i, s in enumerate(sections, 1):
            flag = "  <- over the ceiling" if s["score"] > AI_MAXIMUM else ""
            print(f"  section {i}: {s['score']:>3}%  ({s['chars']} chars){flag}")
    print()
    passed = real <= AI_TARGET and worst <= AI_MAXIMUM
    reason = ("" if passed else
              f"  (overall {real}% vs target {AI_TARGET}%; worst section {worst}% vs "
              f"ceiling {AI_MAXIMUM}%)")
    print(f"gate -> {'PASS' if passed else 'FAIL (still reads AI)'}{reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
