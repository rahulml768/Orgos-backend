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

from urllib.parse import urlparse

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


def _is_reddit_thread(url: str) -> bool:
    try:
        parsed = urlparse((url or "").strip())
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    return host.endswith("reddit.com") and "/comments/" in parsed.path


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
            "HARD RULES: a thread is a real link from find_reddit_threads or from the founder - "
            "never one you made up. The company is mentioned only when it directly answers the "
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
                "true and useful to add.",
                {
                    "thread_url": {"type": "string", "description": "the thread's reddit.com link"},
                    "thread_title": {"type": "string"},
                    "thread_text": {"type": "string",
                                    "description": "what the person wrote, as found by the search"},
                    "subreddit": {"type": "string"},
                },
                ["thread_url", "thread_title"],
            ),
        ]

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
            return ({"success": False, "error": found.get("error") or "Reddit search failed",
                     "instruction": "Say plainly that Reddit could not be searched, and why. "
                                    "Do not suggest threads from memory."},
                    {"type": "reddit_threads", "count": 0, "agent": self.ROLE})
        posts = [p for p in found.get("posts") or [] if _is_reddit_thread(p.get("url") or "")]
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
        if not _is_reddit_thread(url):
            return self._err("draft_reddit_reply",
                             "thread_url must be a reddit.com thread link (/comments/...) "
                             "from find_reddit_threads or from the founder")
        if not title:
            return self._err("draft_reddit_reply", "thread_title required")
        if url not in self.__dict__.get("_seen_threads", ()) and url not in (self._task or ""):
            return self._err("draft_reddit_reply",
                             "that link did not come from find_reddit_threads or from the "
                             "founder's request - search first, and draft only to a thread "
                             "that search returned")
        text = (args.get("thread_text") or "").strip()
        sub = (args.get("subreddit") or "").strip()
        data = self._llm_json_ctx(
            f"Reddit thread in {sub or 'a subreddit'}: \"{title}\".\n"
            f"What the person wrote: {text[:1500] or '(only the title was available)'}\n\n"
            "Decide whether the company has something TRUE and USEFUL to tell the person who "
            "asked, using only what the company's records say about itself. Then write the "
            "reply.\n"
            "- Answer the question first, in plain words, like a person in that subreddit - "
            "no headings, no bullet-point pitch, no marketing language.\n"
            "- Mention the company only if it directly answers what was asked; then in the "
            "first person and plainly (\"I work on...\"). No link unless the person asked.\n"
            "- Nothing about a feature, price or result that is not in the records.\n"
            "- If the title alone is too little to answer well, or the honest answer is that "
            "something else fits them better, set fits to false and say why.\n"
            "Return JSON: {\"fits\": true|false, \"why\": str (one sentence), \"reply\": str "
            "(empty when fits is false), \"mentions_company\": true|false}",
            recall_query=f"{title} {sub}",
            max_tokens=1200,
        )
        if not data:
            return self._empty_llm("draft_reddit_reply")
        if not data.get("fits") or not str(data.get("reply") or "").strip():
            return (
                {"success": True, "drafted": False, "why_not": data.get("why") or "",
                 "instruction": "No reply was drafted for this thread. Tell the founder it was "
                                "passed on and the reason."},
                {"type": "reddit_reply", "drafted": False, "agent": self.ROLE})
        reply = str(data["reply"]).strip()
        summary = (
            f"Thread: {title}\n{url}\n\nDRAFT REPLY (not posted - post it yourself from your "
            f"own Reddit account):\n\n{reply}\n\nWhy this thread: {data.get('why') or ''}\n"
            + ("It mentions the company, in the first person: check the subreddit's rule on "
               "self-promotion before posting."
               if data.get("mentions_company")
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
