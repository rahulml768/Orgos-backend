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
# WHAT MAKES A SENTENCE HINGLISH IS ITS GLUE, NOT ITS VERBS.
#
# The first version of this listed things the founder might ASK for - karo, banao, batao,
# likho - and missed anything phrased as a statement or a question about the past. Measured:
# "pichhle hafte 200 conversions aaye the na, wo kaise the?" matched nothing, so no language
# rule reached the specialist, and the answer came back in देवनागरी - the one thing the rule
# exists to prevent.
#
# Postpositions, pronouns, question words and tense markers are the durable signal: they
# appear in almost every Hindi sentence whatever it is about, and unlike vocabulary they do
# not change with the topic. Words that collide with English are deliberately left out -
# "the", "me", "to", "hi", "so", "par" would each fire on ordinary English and turn every
# message into a Hinglish one, which is the same failure pointing the other way.
_HINGLISH_TOKEN_RE = re.compile(
    r"(?i)\b("
    # asking
    r"kya|kyu|kyun|kaise|kaisa|kaisi|kitna|kitne|kitni|kahan|kaun|kaunsa|konsa|konse|kab|"
    # being and having
    r"hai|hain|hoon|hun|tha|thi|thay|hua|hue|hui|"
    # doing, in the tenses a founder actually writes in
    r"karo|karna|kar\s?do|kiya|kiye|karta|karte|karti|"
    r"raha|rahe|rahi|gaya|gaye|gayi|diya|diye|liya|aaya|aaye|aayi|"
    r"banao|bana\s?do|banaya|dikhao|dikha\s?do|suno|bolo|batao|bata\s?do|samajh|"
    r"likho|likh\s?do|dekho|dekh\s?lo|bhejo|bhej\s?do|"
    # negation and modality
    r"nahi|nahin|mat|chahiye|chahie|sakta|sakte|sakti|padega|padegi|"
    # pointing at things
    r"mera|meri|mere|hamara|hamare|hamari|tumhara|tumhare|aapka|aapke|apna|apne|"
    r"yeh|woh|iska|uska|inka|unka|wala|wale|wali|"
    # time and quantity
    r"pichhle|pichhla|pichla|agle|abhi|kal|aaj|hafte|mahine|saal|"
    r"thoda|zyada|bahut|bhut|sirf|"
    # the connective tissue that carries no English meaning
    r"ka|ki|ke|ko|mein|jaise|matlab|kyunki|lekin|magar|phir|wahi|bas|"
    r"accha|acha|theek|thik|bhai|yaar"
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


def has_devanagari(text: str) -> bool:
    """The text itself contains Devanagari letters - not whether anyone ASKED for Hindi."""
    return bool(_DEVANAGARI_RE.search(text or ""))


_ENGLISH_WORDS_RE = re.compile(
    r"(?i)\b(the|and|for|with|that|this|you|your|from|before|until|my|our|have|will|what|please|can|about)\b")


def is_english(text: str) -> bool:
    """Latin-script prose that is English: several common English function words, no Hindi glue.

    Used only to NAME the language to the model; a wrong 'no' just means the generic reminder runs.
    """
    t = text or ""
    if not t.strip() or has_devanagari(t) or is_hinglish_latin(t):
        return False
    return len(_ENGLISH_WORDS_RE.findall(t)) >= 3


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


def founder_register(text: str) -> str:
    """Which register the founder is writing in: 'hi', 'hinglish' or 'en'.

    Named once here so the answer is the same everywhere it is asked. Guessing it again
    downstream is how it gets guessed differently: read off a specialist's task, it came
    back 'hi' because the rule forbidding Devanagari contains the word, and then 'en'
    because the task is Alex's English restatement and the founder's own words are not in
    it at all. The register belongs to the founder, so it travels from where they typed.
    """
    if wants_devanagari_hindi(text or ""):
        return "hi"
    if is_hinglish_latin(text or ""):
        return "hinglish"
    return "en"


def publish_register(text: str) -> str:
    """Language of captions and words on the image — not of the chat.

    A founder typing "linkedin pe daal de yaar" is talking to Alex, not asking LinkedIn
    to read Hinglish. Customer-facing copy stays English unless they asked for Hindi or
    Hinglish posts, or wrote the request itself in Devanagari.

    Strips our own LANGUAGE preamble first. That block names "Hinglish" as a word, and
    live: Quinn's task was the preamble plus the founder chat, so publish_register
    read the example "hinglish post" as the founder asking for Hinglish captions.
    """
    t = strip_language_block(text or "")
    if wants_devanagari_hindi(t):
        return "hi"
    if _HINGLISH_ASK_RE.search(t):
        return "hinglish"
    return "en"


def publish_language_instruction(user_message: str, task: str = "") -> str:
    """One line the post writers put in the prompt so chat register cannot leak in."""
    blob = f"{user_message or ''}\n{task or ''}"
    reg = publish_register(blob)
    if reg == "hi":
        return (
            "PUBLISH LANGUAGE: captions and any words on the image are spoken "
            "Devanagari Hindi."
        )
    if reg == "hinglish":
        return (
            "PUBLISH LANGUAGE: captions and any words on the image are Hinglish "
            "(Hindi in Latin letters). Do not switch into देवनागरी."
        )
    return (
        "PUBLISH LANGUAGE: captions and any words on the image are English. "
        "The founder may chat in Hinglish; that is not the post language."
    )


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

    # THE RULE IS ABOUT EVERYTHING THE FOUNDER READS, not about captions.
    #
    # This block used to say "write social captions / post copy in Hinglish" and nothing
    # else, because captions were where the mistake was first noticed. So a specialist
    # writing anything ELSE - a report, a table, a plan - read a rule about captions,
    # correctly concluded it was not writing one, and wrote in whatever it liked.
    # Measured: asked in Latin Hinglish which keywords were wasting money, the ads manager
    # returned its entire report in देवनागरी, headings and all, with this block present in
    # its task the whole time.
    #
    # So the general rule comes first and the caption case is an instance of it. What the
    # founder reads is not one artefact type - it is the summary, the headings, the cells
    # of a table, the name of a file, and the sentence handed back to Alex.
    lines = [
        "LANGUAGE (from the founder - non-negotiable):",
    ]
    if need_dev:
        lines.append(
            "- The founder writes in Devanagari Hindi. EVERYTHING they will read is in "
            "natural, spoken Devanagari Hindi - the summary, every heading, the cells of "
            "any table, the title of any file, and the sentence you hand back. Not "
            "textbook Hindi, not English."
        )
    elif need_hinglish:
        lines.append(
            "- The founder writes Hinglish in Latin letters. Speak TO THEM in that "
            "register - the summary, every heading, the cells of any table, the title of "
            "any file, and the sentence you hand back. Do NOT move them into देवनागरी: "
            "they chose Latin script themselves."
        )
        if publish_register(blob) == "en":
            lines.append(
                "- PUBLISHED SOCIAL POSTS ARE ENGLISH. Captions, hashtags body, and any "
                "words drawn on the image are English. A chat in Hinglish is not an "
                "instruction to publish in Hinglish. Only write Hindi or Hinglish copy "
                "if they explicitly asked (\"hindi mein\", \"hinglish post\")."
            )
    lines.append(
        "- Chat, reports and handbacks follow their register. Captions and on-image "
        "copy are English unless they explicitly asked for Hindi or Hinglish posts."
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
