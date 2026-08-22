"""Founder language preference - mirror THEIR register, never upgrade it.

Measured mistakes:
- Founder writes Hinglish ("instagram post banao") → we answered in English corporate,
  OR we "helpfully" switched captions into देवनागरी. Wrong. Hinglish in → Hinglish out.
- Devanagari / explicit "hindi mein" → then Devanagari captions are right.

Also: brand lock is COMPANY-PROFILE dynamic. Never hardcode "no payments" - tomorrow the
workspace may be a fintech (payments ARE the product) or Tesla. Inventing a category the
profile does not state is the bug; banning a category forever is not.
"""

from __future__ import annotations

import re

#: Devanagari block - founder already chose Hindi script.
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

#: Explicit ask for Devanagari Hindi (not Hinglish).
_HINDI_DEVANAGARI_ASK_RE = re.compile(
    r"(?i)\b(hindi|हिंदी|हिन्दी|devanagari|देवनागरी)\b"
    r"|\b(hindi|हिंदी|हिन्दी)\s*(mein|mai|me|में)\b"
)

#: Explicit ask for Hinglish / Roman Hindi.
_HINGLISH_ASK_RE = re.compile(r"(?i)\bhinglish\b")

#: Common Roman-Hindi / Hinglish tokens. Typos included where founders write them.
_HINGLISH_TOKEN_RE = re.compile(
    r"(?i)\b("
    r"kya|kyu|kyun|hai|hain|hoon|hun|nahi|nahin|mat|chahiye|chahie|bhai|yaar|"
    r"karo|karna|kar\s?do|banao|bana\s?do|dikhao|suno|bolo|batao|samajh|"
    r"accha|acha|theek|thik|bas|abhi|phir|wahi|yeh|woh|iska|uska|"
    r"post\s?banao|copy\s?banao|likho|likh\s?do"
    r")\b"
)


def wants_devanagari_hindi(text: str) -> bool:
    """Captions in देवनागरी only when the founder chose that script or said 'hindi'."""
    t = (text or "").strip()
    if not t:
        return False
    if _DEVANAGARI_RE.search(t):
        return True
    # Explicit Hindi ask - but NOT if they also said hinglish (Roman wins).
    if _HINGLISH_ASK_RE.search(t):
        return False
    return bool(_HINDI_DEVANAGARI_ASK_RE.search(t))


def wants_hinglish_captions(text: str) -> bool:
    """Roman-script Hinglish captions - founder spoke Hinglish or asked for hinglish.

    Must NOT fire when they asked for Devanagari Hindi.
    """
    t = (text or "").strip()
    if not t or wants_devanagari_hindi(t):
        return False
    if _HINGLISH_ASK_RE.search(t):
        return True
    return is_hinglish_latin(t)


def wants_hindi_captions(text: str) -> bool:
    """Back-compat alias: Devanagari Hindi only (not Hinglish)."""
    return wants_devanagari_hindi(text)


def is_hinglish_latin(text: str) -> bool:
    """Latin-script message with Hindi words - Alex must not answer in English."""
    t = (text or "").strip()
    if not t or _DEVANAGARI_RE.search(t):
        return False
    return bool(_HINGLISH_TOKEN_RE.search(t))


#: How the block above starts. Kept next to the code that writes it so the two cannot
#: drift - a stripper that no longer matches its own prefix fails silently.
_LANGUAGE_BLOCK_HEAD = "LANGUAGE (from the founder"


def strip_language_block(task: str) -> str:
    """A delegated task with the injected language preamble taken back off.

    The block is prepended to every Marketing delegate, so anything that STORES a task -
    workflow memory above all - stores the preamble instead of the request. Measured: five
    remembered `google_ads_manager` workflows, every one of them 220 characters of language
    rules and not a word about the job. Worse than useless, because they are retrieved by
    meaning: identical boilerplate matches every future task equally well, so the planner
    is handed five near-identical non-answers under the heading "how you handled this
    before" - and plans from that instead of from the tools in front of it.

    Only strips its own prefix, and returns the task untouched when it is not there.
    """
    t = (task or "").lstrip()
    if not t.startswith(_LANGUAGE_BLOCK_HEAD):
        return task or ""
    # The block is a run of "- " lines ending in a blank line, by construction above.
    _, _, rest = t.partition("\n\n")
    return (rest or t).strip()


def deliverable_language_block(user_message: str, task: str = "") -> str:
    """Prepended to every Marketing (etc.) delegate so specialists see the language rule.

    Prepended (not appended): director backstops truncate task text to ~300 chars when
    inventing Blake/Jordan sub-tasks, so a suffix would be dropped.
    """
    blob = f"{user_message or ''}\n{task or ''}"
    user = user_message or ""
    need_dev = wants_devanagari_hindi(blob)
    need_hinglish = wants_hinglish_captions(blob) or (
        is_hinglish_latin(user) and not need_dev
    )
    if not need_dev and not need_hinglish:
        return ""

    lines = [
        "LANGUAGE (from the founder - non-negotiable):",
    ]
    if need_dev:
        lines.append(
            "- Write social captions / post copy in natural native Hindi (Devanagari). "
            "Not English. Not textbook explainers. Short, spoken, punchy."
        )
    elif need_hinglish:
        lines.append(
            "- Write social captions / post copy in Hinglish (Hindi in Roman / Latin "
            "letters) - the same register the founder used. Do NOT switch into "
            "देवनागरी. Do NOT write English corporate brochure copy."
        )
    if is_hinglish_latin(user) and not need_dev:
        lines.append(
            "- Alex chat handback notes: Latin-script Hinglish. Never invent an English "
            "'Your report is ready' framing for their social post."
        )
    lines.append(
        "- COMPANY LOCK: only OUR company from the company profile on file. Depict and "
        "name only what that profile says we sell. Never invent another brand's name/"
        "logo, and never invent a product category the profile does not state - whatever "
        "category that happens to be for THIS company."
    )
    return "\n".join(lines) + "\n\n"


def company_lock_image_rules(company_name: str, profile_line: str) -> str:
    """Profile-grounded image rails - no hardcoded banned categories.

    A fintech workspace should SHOW payments. An AI-ops workspace must not invent them.
    The rule is fidelity to the profile, not a static deny-list.
    """
    name = (company_name or "").strip() or "this company"
    profile = (profile_line or "").strip()
    bits = [
        f"Brand lock: advertise ONLY '{name}' - no other company name or logo.",
        "PRODUCT FIDELITY: show ONLY what this company's profile says we do/sell. "
        "Do not invent a nearby category, stock fintech/CRM/auto slogan, or any product "
        "claim that is not in the profile. If the profile IS payments/fintech, payments "
        "copy is correct; if it is not, do not invent it.",
        "Prefer little or no slogan text. If text appears, use only words grounded in "
        f"the profile (or the company name '{name}'). Never a made-up tagline.",
    ]
    if profile:
        bits.insert(1, f"What we actually are (source of truth): {profile[:500]}")
    else:
        bits.append(
            "No company profile on file - use ONLY the company name; do not invent "
            "what the product does."
        )
    return " ".join(bits)
