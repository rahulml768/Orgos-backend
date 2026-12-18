"""The Reddit specialist: finds the threads where an honest answer helps, drafts it, and
puts it in front of the founder.

Reddit is the one channel here where promotion is punished by the readers themselves and
by the subreddit's moderators, so the work is the reverse of a posting queue: the thread
comes first, then whether the company has anything true and useful to say to the person who
asked, and only then a reply. Most threads should end at "not ours to answer".

It never posts. Reddit has no way to post as the company from here, and a reply that goes
out under the wrong tone cannot be taken back - so each draft is a card for the founder,
with the thread's link, and the founder posts it from their own account.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


#: A question quoted in the task: 'how did you get...?' or “...?”.
_QUOTED_QUESTION = re.compile(r"[\"'“‘]([^\"'“”‘’]{12,300}\?)[\"'”’]")


def _without_unsourced(reply: str, records: str) -> str:
    """The reply without any sentence carrying a figure the records do not hold.

    Allowed to give common advice, the drafter closed a helpful reply with "[Agentra's AI
    employee ... sent to 200 prospects, achieving a 12% open rate]" - a result nobody had.
    """
    import re
    from app.services.content.claim_checks import unsourced_claims
    # Each comes back as "<kind>: <the text>"; the text is what sits in the sentence.
    flagged = [f.split(": ", 1)[-1] for f in unsourced_claims(reply, records)]
    if not flagged:
        return reply
    log.warning(f"Reddit draft: left out unsourced claims {flagged[:4]}")
    kept = []
    for para in reply.split("\n"):
        sentences = re.split(r"(?<=[.!?\]])\s+", para)
        para = " ".join(s for s in sentences if not any(f in s for f in flagged)).strip()
        if para or not kept or kept[-1]:
            kept.append(para)
    return "\n".join(kept).strip()


#: A sentence that says the person posting makes the thing they name: "I built...", "I run...", "my company".
_DISCLOSED = re.compile(
    r"\b(?:I|we)(?:'ve|\s+have|'m|\s+am)?\s+(?:built|build|building|run|running|founded|started|made|make|"
    r"created|work\s+on|working\s+on|own)\b|\bmy\s+(?:own\s+)?(?:company|product|startup|tool|team|app)\b|"
    r"\bour\s+(?:company|product|startup|tool|app)\b|\bdisclos\w*|\bI'?m\s+(?:the\s+)?(?:co-?)?founder\b",
    re.I)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]


def _names_us(sentence: str, names: list[str]) -> bool:
    return any(re.search(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])", sentence, re.I) for n in names if n)


def reply_faults(reply: str, names: list[str]) -> list[str]:
    """What is wrong with a reply that names us, as fixes.

    Asked how others track client approvals, the drafter answered "I use <our product> for that" - a
    founder posting it from their own account would be passing their product off as a stranger's
    recommendation, which Reddit's readers and moderators treat as the worst kind of post."""
    sentences = _sentences(reply)
    naming = [s for s in sentences if _names_us(s, names)]
    faults = []
    if naming and _names_us(sentences[0], names):
        faults.append("It opens on our company. Answer the question fully first, in general terms a "
                      "stranger can use; our company may come after, in one sentence at most.")
    if naming and not any(_DISCLOSED.search(s) for s in naming):
        faults.append("It names our company as if a neutral user recommended it. The founder posts this from "
                      "their own account: wherever the company is named, say plainly in the same sentence that "
                      "they make it (\"I built...\", \"I run...\") - or leave the company out.")
    return faults


def _without_us(reply: str, names: list[str]) -> str:
    """The reply with every sentence naming us taken out - what is left is the help."""
    return " ".join(s for s in _sentences(reply) if not _names_us(s, names)).strip()


def _subreddit_of(url: str) -> str:
    m = re.search(r"/r/([A-Za-z0-9_]+)/comments/", url or "")
    return f"r/{m.group(1)}" if m else ""


def _is_reddit_thread(url: str) -> bool:
    try:
        parsed = urlparse((url or "").strip())
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    return host.endswith("reddit.com") and "/comments/" in parsed.path


#: A Reddit thread link anywhere in text, with the post id it points at.
_THREAD_LINK = re.compile(r"(?:https?://)?(?:[\w-]+\.)?reddit\.com/r/\w+/comments/(\w+)[^\s)\]>\"'*]*", re.I)


def invented_threads(text: str, seen, given: str = "") -> list[str]:
    """The thread links in text that no search in this run returned and nobody gave us.

    Written by hand with nobody watching, a step came back with three "threads" -
    /comments/1a2b3c/, /comments/4d5e6f/, /comments/7g8h9i/ - each with a reply drafted to it.
    None exists, and the step was marked done. A link is checked by the post it points at,
    so a reworded slug on a real thread still counts as that thread."""
    known = {m.group(1).lower() for m in _THREAD_LINK.finditer(" ".join(list(seen or ()) + [given or ""]))}
    out = []
    for m in _THREAD_LINK.finditer(text or ""):
        if m.group(1).lower() not in known and m.group(0) not in out:
            out.append(m.group(0))
    return out


class RedditSpecialist(ContentBaseAgent):

    ROLE = "reddit_specialist"

    def _specialty_brief(self) -> str:
        return (
            "You are the Reddit Specialist on the social team - community answers on Reddit, "
            "nothing else.\n"
            "HOW THIS CHANNEL WORKS: people there ask real questions and distrust companies. A "
            "reply earns its place by answering the question first and being useful to a "
            "stranger who never hears of us. Most threads are not ours to answer: say so and "
            "move on. A thread is worth a reply only when we know something true that helps "
            "the person who asked.\n"
            "WHAT YOU DO: find_reddit_threads for a topic the company actually works on (read "
            "what comes back, do not guess at threads); draft_reddit_reply for one real thread "
            "you were given, which also puts the draft in front of the founder.\n"
            "HARD RULES: a thread is a real link from find_reddit_threads or from the founder, or "
            "a question the founder pasted - then draft_reddit_reply with thread_url empty "
            "and their question as thread_title; never ask them for a link they did not "
            "need to give. Never one you made up. The company is mentioned only when it directly answers the "
            "question, and then in the first person and plainly (\"I work on...\"). No link "
            "unless the person asked for one. Nothing about the product, a price or a result "
            "that is not in the company's records. You cannot read a subreddit's rules from "
            "here, so say that the founder should check its rule on self-promotion before "
            "posting. You never post: the draft is the founder's to post, from their own "
            "account."
        )

    def _delegated_task_suffix(self) -> str:
        return (
            "\n\nDelegated Reddit task. Find threads with find_reddit_threads, choose the one "
            "or two where a true, useful answer exists, and draft those with "
            "draft_reddit_reply. Report the threads you passed on and why in a line each. "
            "If none are worth answering, say that - an empty result is the right one."
        )

    def _extra_tools(self) -> list:
        return [
            tool(
                "find_reddit_threads",
                "Search Reddit for threads on a topic the company works on - questions "
                "people are asking, comparisons, \"what do you use for...\". Returns real "
                "threads with their links, never invented ones.",
                {
                    "topic": {"type": "string", "description": "what people would be asking about"},
                    "subreddit": {"type": "string", "description": "optional: limit to one subreddit"},
                },
                ["topic"],
            ),
            tool(
                "draft_reddit_reply",
                "Draft a reply to ONE real Reddit thread and put it in front of the founder "
                "for approval. Nothing is posted. Declines when the company has nothing "
                "true and useful to add. When the founder pasted the question itself and "
                "gave no link, leave thread_url empty and pass their question as "
                "thread_title - the reply still goes through here, never written by hand.",
                {
                    "thread_url": {"type": "string",
                                   "description": "the thread's reddit.com link; empty when the founder only pasted the question"},
                    "thread_title": {"type": "string"},
                    "thread_text": {"type": "string",
                                    "description": "what the person wrote, as found by the search"},
                    "subreddit": {"type": "string"},
                },
                ["thread_title"],
            ),
        ]

    def run(self, task: str, context: str = "") -> dict:
        """A question the founder quoted, with no link, is drafted straight away. Asked for a
        reply to "how did you get your first customers...?", the model asked for the URL on
        two runs and refused on a third - the draft tool, with its honesty checks, never ran."""
        asked = _QUOTED_QUESTION.search(task or "")
        self._given = f"{task or ''}\n{context or ''}"
        if not asked or "reddit.com" in (task or "").lower():
            return super().run(task, context)
        self._task = task
        self._tools_used = ["draft_reddit_reply"]
        sub = re.search(r"(?<![\w/])r/\w+", task)
        res, action = self._draft_reply({"thread_url": "", "thread_title": asked.group(1).strip(),
                                         "subreddit": sub.group(0) if sub else ""})
        if res.get("drafted"):
            output = (f"DRAFT REPLY (not posted - post it yourself from your own Reddit account):"
                      f"\n\n{res['reply']}\n\nIt waits for your approval; nothing is posted. If it "
                      "mentions the company, check the subreddit's rule on self-promotion first.")
        else:
            output = res.get("why_not") or res.get("error") or "No reply was drafted."
        return self._result(output, [action], [])

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        made_up = invented_threads(base.get("output") or "", self.__dict__.get("_seen_threads", ()),
                                   self.__dict__.get("_given") or self._task or "")
        if made_up:
            log.warning(f"Reddit: withdrew a reply naming threads no search returned {made_up[:3]}")
            why = self.__dict__.get("_search_failed")
            base["output"] = (
                "No Reddit replies this time. What I wrote named threads that no Reddit search here "
                "returned (" + ", ".join(made_up[:3]) + "), so they may not exist and a reply to them "
                "cannot be posted. "
                + (f"Reddit could not be searched: {why}." if why else
                   "It needs another run that searches Reddit first."))
            base["invented_threads"], base["withdrawn"] = made_up, True
        return base

    def _company_records(self) -> str:
        """What the company has on record about itself, for checking a draft's figures."""
        try:
            company = self._agents.get_company(self.company_id) or {}
            return " ".join(str(company.get(k) or "") for k in ("description", "knowledge"))
        except Exception as e:  # noqa: BLE001
            log.debug(f"company records not read for the reply check: {e}")
            return ""

    def _our_names(self) -> list[str]:
        """Our company's name and the product names in its brand dictionary - what "names us" means."""
        names = [(self._company_name() or "").strip()]
        try:
            from app.services.company import brand_dictionary
            names += [str(t) for t in brand_dictionary.load(self._memory, self.company_id).get("canonical_terms") or []]
        except Exception as e:  # noqa: BLE001
            log.debug(f"brand names unavailable for the reply check: {e}")
        return [n for n in dict.fromkeys(names) if len(n) >= 3]

    def _read_thread(self, url: str) -> dict:
        """The post and the replies already in it, when Reddit can be read; {"closed": why} for a thread
        that no longer takes replies. {} when it cannot be read - the draft then says so."""
        from app.services.content.social_research_service import reddit_thread
        try:
            t = reddit_thread(url, top_comments=6)
        except Exception as e:  # noqa: BLE001
            log.debug(f"thread not read: {e}")
            return {}
        if not t.get("success"):
            return {}
        if t.get("locked") or t.get("archived"):
            return {"closed": "The thread is " + ("locked" if t.get("locked") else "archived")
                              + " - Reddit no longer takes replies on it."}
        return {"body": str(t.get("body") or ""),
                "comments": [str(c.get("text") or "") for c in t.get("top_comments") or [] if c.get("text")]}

    def _execute_extra(self, name: str, args: dict):
        handlers = {"find_reddit_threads": self._find_threads,
                    "draft_reddit_reply": self._draft_reply}
        fn = handlers.get(name)
        return fn(args) if fn else None

    def _find_threads(self, args: dict):
        topic = (args.get("topic") or self._task or "").strip()
        if not topic:
            return self._err("find_reddit_threads", "topic required")
        from app.services.content.social_research_service import reddit_search
        found = reddit_search(topic, (args.get("subreddit") or "").strip(), limit=8)
        if not found.get("success"):
            self._search_failed = found.get("error") or "Reddit search failed"
            return ({"success": False, "error": found.get("error") or "Reddit search failed",
                     "instruction": "Say plainly that Reddit could not be searched, and why. "
                                    "Do not suggest threads from memory."},
                    {"type": "reddit_threads", "count": 0, "agent": self.ROLE})
        posts = [{**p, "subreddit": p.get("subreddit") or _subreddit_of(p.get("url") or "")}
                 for p in found.get("posts") or [] if _is_reddit_thread(p.get("url") or "")]
        # What this run has actually seen, so a reply can only be drafted to a thread that
        # exists: a well-formed link is not proof of one, and a model will write a plausible
        # /comments/ path from nothing.
        self.__dict__.setdefault("_seen_threads", set()).update(p["url"] for p in posts)
        return (
            {"success": True, "topic": topic, "threads": posts, "note": found.get("note"),
             "instruction": ("These are the only threads that exist for this search. Pick the "
                             "ones where the company knows something true and useful for the "
                             "person who asked; say why you passed on the rest. If none "
                             "qualify, say that.") if posts
                            else "No threads found. Say so; do not invent any."},
            {"type": "reddit_threads", "count": len(posts), "agent": self.ROLE},
        )

    def _draft_reply(self, args: dict):
        url = (args.get("thread_url") or "").strip()
        title = (args.get("thread_title") or "").strip()
        # The founder pasting the question is a thread they were given. Refusing it sent the
        # reply around this tool, and the hand-written one claimed "it started pulling in our
        # first customers right away" - a result no record holds.
        pasted = not url and len(title) >= 12 and title.lower() in (self._task or "").lower()
        if not pasted and not _is_reddit_thread(url):
            return self._err("draft_reddit_reply",
                             "thread_url must be a reddit.com thread link (/comments/...) "
                             "from find_reddit_threads or from the founder")
        if not title:
            return self._err("draft_reddit_reply", "thread_title required")
        if not pasted and url not in self.__dict__.get("_seen_threads", ()) \
                and url not in (self._task or ""):
            return self._err("draft_reddit_reply",
                             "that link did not come from find_reddit_threads or from the "
                             "founder's request - search first, and draft only to a thread "
                             "that search returned")
        text = (args.get("thread_text") or "").strip()
        # What the founder copied off the thread is the thread, read: Reddit can no longer be read from here
        # without a key, and the founder can open it. Left out of the call, it is taken from their message.
        copied = False
        if not text and url and url in (self._task or ""):
            rest = " ".join((self._task or "").replace(url, " ").split())
            text, copied = (rest, True) if len(rest) >= 200 else ("", False)
        flat = " ".join(text.split())
        copied = copied or (len(flat) >= 200 and flat[:150] in " ".join((self._task or "").split()))
        sub = (args.get("subreddit") or "").strip() or _subreddit_of(url)
        thread = self._read_thread(url) if url else {}
        if thread.get("closed"):
            return (
                {"success": True, "drafted": False, "why_not": thread["closed"],
                 "instruction": "No reply was drafted: the thread no longer takes replies. Say so."},
                {"type": "reddit_reply", "drafted": False, "agent": self.ROLE})
        body = thread.get("body") or text
        said = thread.get("comments") or []
        names = self._our_names()

        def write(fix: str = "") -> dict:
            # No marketing critic here. It judges copy against who we are and rewrites it to say so; a
            # reply on Reddit is judged by a stranger on whether it helped, and a pitch is what gets it
            # removed.
            return self._llm_json_ctx(
                f"Reddit thread in {sub or 'a subreddit'}: \"{title}\".\n"
                + (f"WHAT THE FOUNDER COPIED FROM THE THREAD - the post, and any replies already in it (do "
                   f"not repeat what a reply already said; add what is missing):\n{body[:3000]}\n"
                   if copied and not thread.get("body") else
                   f"What the person wrote: {body[:1500] or '(only the title was available)'}\n")
                + (("WHAT OTHERS HAVE ALREADY ANSWERED (do not repeat it; add what is missing):\n"
                    + "\n".join(f"- {c[:400]}" for c in said[:6]) + "\n") if said else "")
                + "\nDecide whether we can tell the person who asked something TRUE and USEFUL, then "
                "write the reply. "
                + ("The founder chose this question, so it is ours to answer if we can help. " if pasted else
                   "It must also sit in our company's own field: a question outside it is not ours to "
                   "answer, however easy - set fits to false. ")
                + "Practical advice that is common knowledge in the field needs no "
                "record - it is what a helpful person in that subreddit would say. Anything about "
                "the company itself (what it does, its customers, its results) comes only from the "
                "company's records.\n"
                "- Answer the question first and fully, in plain words, like a person in that "
                "subreddit - no headings, no bullet-point pitch, no marketing language, and under 150 "
                "words unless the question needs more. The answer must help someone who never uses our "
                "product. Never invent the founder's own experience (\"I usually...\", \"when I ran "
                "...\"): give the advice as advice.\n"
                "- The founder posts this from their own account. Mention the company only if it "
                "directly answers what was asked, at most once, after the answer - and in that "
                "same sentence say plainly that they make it (\"I built...\", \"I run...\"). Never "
                "write as a user recommending it (\"I use X\", \"a tool like X\"). No link unless "
                "the person asked.\n"
                "- Nothing about a feature, price or result that is not in the records.\n"
                "- If the post is too little to answer well, or the honest answer is that "
                "something else fits them better, set fits to false and say why.\n"
                + (f"YOUR LAST DRAFT WAS TURNED DOWN: {fix}\n" if fix else "")
                + "Return JSON: {\"fits\": true|false, \"why\": str (one sentence), \"reply\": str "
                "(empty when fits is false)}",
                recall_query=f"{title} {sub}",
                max_tokens=1200,
                critique_copy=False,
            )

        data = write()
        if not data:
            return self._empty_llm("draft_reddit_reply")
        faults = reply_faults(str(data.get("reply") or ""), names) if data.get("fits") else []
        if faults:
            data = write(" ".join(faults)) or data
        if not data.get("fits") or not str(data.get("reply") or "").strip():
            return (
                {"success": True, "drafted": False, "why_not": data.get("why") or "",
                 "instruction": "No reply was drafted for this thread. Tell the founder it was "
                                "passed on and the reason."},
                {"type": "reddit_reply", "drafted": False, "agent": self.ROLE})
        reply = _without_unsourced(str(data["reply"]).strip(), self._company_records())
        if reply_faults(reply, names):
            # Twice it named us the wrong way: the help stays, our part goes.
            log.info("Reddit draft: our company taken out - it was not named as ours")
            reply = _without_us(reply, names)
        if not reply:
            return (
                {"success": True, "drafted": False,
                 "why_not": "Without the line about our company there was nothing left that helps.",
                 "instruction": "No reply was drafted. Tell the founder it was passed on and why."},
                {"type": "reddit_reply", "drafted": False, "agent": self.ROLE})
        # Read off the reply, not the model's say-so: naming us, or saying "I work on a tool for this", is
        # self-promotion to a subreddit's rules either way.
        mentions = any(_names_us(s, names) or _DISCLOSED.search(s) for s in _sentences(reply))
        basis = ("Written from the thread and the replies already in it." if thread.get("body") or said
                 else "Written from the thread text you pasted." if copied
                 else "Written from the question you pasted." if pasted
                 else "Written from the search snippet - the thread itself was not read: read it, and "
                      "the replies already there, before posting.")
        summary = (
            f"Thread: {title}\n{url}\n\nDRAFT REPLY (not posted - post it yourself from your "
            f"own Reddit account):\n\n{reply}\n\nWhy this thread: {data.get('why') or ''}\n{basis}\n"
            + ("It mentions what you make, and says you make it: check the subreddit's rule on "
               "self-promotion before posting."
               if mentions
               else "It does not mention the company.")
        )
        approved, action = self._request_approval({
            "title": f"Reddit reply: {title[:80]}", "summary": summary, "risk_level": "low"})
        return (
            {"success": True, "drafted": True, "reply": reply, "thread_url": url,
             "approval": approved,
             "instruction": "Show the founder the reply in full and the thread's link. Say it "
                            "waits for their approval and that nothing is posted - they post it."},
            {**action, "agent": self.ROLE},
        )
