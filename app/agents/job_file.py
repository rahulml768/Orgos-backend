"""
The job file - what THIS piece of work is, shared by everyone working on it.

Memory and a job file answer two different questions, and neither can cover for the
other. Memory is what the company has always known - the product, the ICP, past
campaigns, standing decisions - and every agent looks that up for itself, scoped to
its own task. A job file is what only this job knows: what the founder actually
asked for, what has been decided while doing it, and who else is working on which
part. Memory cannot supply any of that, because none of it is written down yet -
the founder said it seconds ago, and the turn is only saved once the reply is done
(see ceo/memory._save_response_memory).

What it replaces is a game of telephone. A request reached a specialist as a chain
of paraphrases - Alex summarised the founder, the director summarised Alex, and the
fourth agent in the chain worked from a summary of a summary with the conditions
quietly dropped. The founder's own words travel in here, unrewritten, so every
agent on the job reads the original rather than somebody's compression of it.

Design notes:

  * ONE OBJECT, PASSED BY REFERENCE. Every handoff carries the same JobFile - it is
    never re-summarised at a hop. That is the entire point.
  * WHO IS DOING WHAT. Assignments are recorded BEFORE the work starts, so agents
    dispatched together can see each other's briefs. Two specialists who cannot see
    each other make choices that do not fit together, and the mismatch only shows up
    when the director tries to combine them.
  * OUTPUTS ARE POINTERS. A short excerpt plus file names, not the whole
    deliverable. Work that genuinely needs an upstream output in full gets it fed
    into its task (see the marketing director's dispatch); the job file is for
    knowing what exists, not for carrying it.
  * BOUNDED. Everything is capped and truncated: this is injected into every agent's
    prompt on every hop, so it must stay cheap or it becomes its own problem.
  * SHARED ACROSS THREADS. Specialists run in parallel, so every mutation takes a
    lock and every read hands back a copy.
"""

from __future__ import annotations

import threading
import re
from copy import deepcopy
from app.agents.auto_brief import (
    BRIEF_CHARS, _ACKNOWLEDGEMENT, brief_snapshot, compile_brief, render_brief,
)

# Caps. Every one of these is a prompt-size decision, not a storage decision.
REQUEST_CHARS = 2000        # the request, verbatim
EARLIER_MAX = 3             # how many earlier asks from this chat are shown
EARLIER_CHARS = 400
ENTRY_CHARS = 300           # a decision / constraint / question line
OUTPUT_CHARS = 400          # excerpt of what somebody delivered
ASSIGN_CHARS = 220          # excerpt of somebody's brief
RENDER_MAX_ENTRIES = 24
#: Hard ceiling on the rendered block. The per-entry caps alone are not a budget: a long
#: job with a dozen specialists and their consults would put several thousand tokens into
#: EVERY agent's prompt, on every hop, which is how a fix for lost context turns into a
#: cost and latency problem of its own. When it does not fit, the oldest entries go first:
#: the request, what was decided, and what is open are what a newcomer needs most.
RENDER_CHARS = 5000
PERSIST_MAX = 12            # entries carried into later turns of the same chat
FILES_PER_ENTRY = 6

#: Kinds an agent may write itself. Assignments and outputs are recorded by the
#: system as they happen - an agent narrating its own progress is noise.
AGENT_KINDS = ("decision", "constraint", "open_question")

_KIND_TITLES = {
    "decision": "DECISIONS AND RULES SO FAR",
    "constraint": "DECISIONS AND RULES SO FAR",
    "open_question": "OPEN - ONLY THE FOUNDER CAN ANSWER THESE",
    "assignment": "WHO IS DOING WHAT ON THIS JOB",
    "output": "DELIVERED SO FAR (pointers - ask for the full text if you need it)",
}

#: How to use the file. Principles, not a procedure: the reader is an agent with its
#: own brief in front of it, and the failure this prevents is it treating a paraphrase
#: of the request as the request.
_HOW_TO_USE = (
    "HOW TO USE THIS FILE:\n"
    "- The request above is the original wording. Your TASK is one piece of it, written by "
    "whoever handed it to you. Where the two disagree - a condition dropped, a subject "
    "swapped, a limit missing - the original wins; follow it and say in one line what you "
    "went with.\n"
    "- Your task is still YOUR piece. Read the rest of the file to fit your work to it, not "
    "to take on somebody else's part or to redo what is already delivered.\n"
    "- Stay consistent with what is already decided here. If your work needs to depart from "
    "one of those, do it deliberately and say why - silently contradicting a teammate is how "
    "two halves arrive that cannot be put together.\n"
    "- Record, with add_to_job_file, any choice you make that others must match to keep this "
    "job coherent, and anything only the founder can settle. A choice nobody else can see is "
    "a choice the next agent will make differently.\n"
    "- Items marked [earlier request] are from previous work in this conversation. They are "
    "background: apply them only where they are genuinely about the same work."
)


def _clean(text: str, limit: int) -> str:
    """One line, bounded. Newlines inside a recorded item would break the layout of
    the block this is rendered into."""
    out = " ".join((text or "").split())
    return out[:limit].strip()


def _earlier_excerpt(text: str) -> str:
    """Keep the subject and trailing constraints when an earlier ask is too long."""
    text = " ".join((text or "").split())
    if len(text) <= EARLIER_CHARS:
        return text
    marker = " ... "
    head = (EARLIER_CHARS - len(marker)) // 2
    tail = EARLIER_CHARS - len(marker) - head
    return text[:head] + marker + text[-tail:]


def _verbatim_excerpt(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    marker = "\n[... middle omitted; retrieve full text if needed ...]\n"
    if limit <= len(marker):
        return text[:limit]
    head = (limit - len(marker)) // 2
    return text[:head] + marker + text[-(limit - len(marker) - head):]


class JobFile:

    def __init__(
        self,
        request: str,
        *,
        requested_by: str = "the founder",
        earlier_requests: list[str] | None = None,
        carried: list[dict] | None = None,
        previous_reply: str = "",
        prior_brief: dict | None = None,
    ):
        self._auto_brief = compile_brief(request, prior=prior_brief,
                                        earlier_requests=earlier_requests or []) if request else {}
        self.request = _verbatim_excerpt(request, REQUEST_CHARS)
        self.requested_by = _clean(requested_by, 80) or "the founder"
        self.previous_reply = _verbatim_excerpt(previous_reply, 1200)
        self.earlier_requests = [
            _earlier_excerpt(r) for r in (earlier_requests or []) if (r or "").strip()
        ][-EARLIER_MAX:]
        self._carried: list[dict] = [
            deepcopy(e) for e in (carried or []) if isinstance(e, dict) and e.get("text")
        ][-PERSIST_MAX:]
        self._entries: list[dict] = []
        self._lock = threading.Lock()

    # ── Opening ───────────────────────────────────────────────────────────────

    @classmethod
    def open(
        cls,
        request: str,
        *,
        requested_by: str = "the founder",
        history: list[dict] | None = None,
        prior: dict | None = None,
    ) -> "JobFile":
        """Start a job file for one request.

        `history` is the chat so far (role/content dicts) - the founder's earlier asks
        come from it verbatim, so a follow-up like a one-word correction still carries
        what it is correcting. `prior` is the job file persisted on an earlier turn of
        the same conversation, so decisions already made are not re-litigated.
        """
        earlier: list[str] = []
        for m in (history or []):
            if (m.get("role") or "") == "user":
                content = (m.get("content") or "").strip()
                if content and content != (request or "").strip():
                    earlier.append(content)
        carried = []
        if isinstance(prior, dict):
            # `carried` means "recorded before this run" - it keeps already-captured
            # decisions from being fed to long-term memory a second time. `earlier` is a
            # different question: was it recorded under a DIFFERENT request? Only then is
            # it background. A workflow's later steps and a founder repeating the same ask
            # are the same job, and labelling their own decisions as background invites
            # the next agent to treat a binding call as optional.
            now = (request or "").strip()[:140]
            carried = [
                {**e, "carried": True, "earlier": (e.get("ask") or "")[:140] != now}
                for e in (prior.get("entries") or [])
                if isinstance(e, dict)
            ]
        previous_reply = ""
        prior_messages = history or []
        for index in range(len(prior_messages) - 1, -1, -1):
            message = prior_messages[index]
            if message.get("role") != "assistant":
                continue
            text = message.get("content") or ""
            # A courtesy exchange is not a new draft. "Thanks" -> "You're welcome"
            # -> "shorten it" still refers to the last substantive output.
            preceding_user = next((m.get("content") or "" for m in reversed(prior_messages[:index])
                                   if m.get("role") == "user"), "")
            if (_ACKNOWLEDGEMENT.fullmatch(preceding_user)
                    and re.fullmatch(r"\s*(?:you(?:'|’)re welcome|you are welcome|anytime|"
                                     r"no problem|happy to help|glad to help)[.!\s]*", text, re.I)):
                continue
            previous_reply = text
            break
        job = cls(request, requested_by=requested_by, previous_reply=previous_reply,
                  earlier_requests=earlier, carried=carried,
                  prior_brief=prior.get("auto_brief") if isinstance(prior, dict) else None)
        if job._auto_brief.get("mode") == "new task":
            job.earlier_requests = []
            job.previous_reply = ""
            job._carried = []
        return job

    # ── Writing ───────────────────────────────────────────────────────────────

    def _add(self, kind: str, by: str, text: str, **extra) -> dict | None:
        text = _clean(text, extra.pop("limit", ENTRY_CHARS))
        if not text:
            return None
        entry = {"kind": kind, "by": _clean(by, 80) or "someone", "text": text, **extra}
        with self._lock:
            self._entries.append(entry)
        return deepcopy(entry)

    def note(self, by: str, kind: str, text: str) -> dict | None:
        """A decision, a constraint, or a question only the founder can answer."""
        if kind not in AGENT_KINDS:
            kind = "decision"
        return self._add(kind, by, text)

    def assign(self, by: str, to: str, task: str) -> dict | None:
        """Who was asked to do what. Recorded before the work starts so the people
        working at the same time can see each other's briefs.

        Deduped on (by, to): the same pair being recorded twice in one job is the
        dispatcher and the delegation handler both reporting the same assignment, not
        two pieces of work.
        """
        to_key = _clean(to, 80).lower()
        by_key = _clean(by, 80).lower()
        if not to_key:
            return None
        with self._lock:
            for e in self._entries:
                if (e.get("kind") == "assignment"
                        and (e.get("to") or "").lower() == to_key
                        and (e.get("by") or "").lower() == by_key):
                    return deepcopy(e)
            text = _clean(task, ASSIGN_CHARS)
            if not text:
                return None
            entry = {"kind": "assignment", "by": _clean(by, 80) or "someone",
                     "to": _clean(to, 80), "text": text}
            self._entries.append(entry)
            return deepcopy(entry)

    def deliver(self, by: str, text: str, files: list[str] | None = None) -> dict | None:
        """What somebody produced: an excerpt and the file names, never the whole thing."""
        names = [_clean(f, 80) for f in (files or []) if (f or "").strip()][:FILES_PER_ENTRY]
        if not (text or "").strip() and not names:
            return None
        return self._add("output", by, text or "(no text - see files)",
                         files=names, limit=OUTPUT_CHARS)

    # ── Reading ───────────────────────────────────────────────────────────────

    def entries(self) -> list[dict]:
        with self._lock:
            return deepcopy(self._carried + self._entries)

    def has_content(self) -> bool:
        """True when this file carries something an agent could not get from its task
        alone - otherwise rendering it just spends tokens repeating the brief."""
        return bool(self.request or self.earlier_requests or self.previous_reply or self.entries())

    def brief_value(self, field: str) -> str:
        """Resolved user requirement for tool implementations, without shared mutation."""
        return str(self._auto_brief.get("fields", {}).get(field, {}).get("value") or "")

    def render(self, viewer: str = "") -> str:
        """The block injected into an agent's prompt. `viewer` marks that agent's own
        row, so a roster reads as colleagues rather than as more instructions."""
        if not self.has_content():
            return ""
        v = (viewer or "").strip().lower()
        out = [
            "JOB FILE - the shared record of this request. Everyone working on it reads "
            "and adds to the same file."
        ]
        if self.request:
            out.append(
                f"\nTHE REQUEST, WORD FOR WORD (bounded excerpt; from {self.requested_by}):\n"
                f'"{self.request}"'
            )
        # The generated brief shares the existing budget. Reserve space for current
        # team decisions before adding background or excerpts of previous replies.
        room = RENDER_CHARS - len("\n".join(out)) - len(_HOW_TO_USE) - 610
        brief = render_brief(self._auto_brief, limit=min(BRIEF_CHARS, max(0, room)))
        if brief:
            out.append("\n" + brief)
        if self.earlier_requests:
            asked = "\n".join(f'- "{r}"' for r in self.earlier_requests)
            block = "\nEARLIER IN THIS CONVERSATION (oldest first):\n" + asked
            room = RENDER_CHARS - len("\n".join(out)) - len(_HOW_TO_USE) - 610
            if len(block) <= room:
                out.append(block)

        if self.previous_reply:
            heading = ("\nPREVIOUS REPLY SHOWN TO THE FOUNDER (reference for edits, not a new task):\n"
                       "When asked to shorten or revise, edit this text; preserve its subject "
                       "and constraints. Shortening means fewer words, not a new expanded draft.\n")
            # Leave room for shared decisions even in a long conversation.
            room = RENDER_CHARS - len("\n".join(out)) - len(_HOW_TO_USE) - len(heading) - 604
            if room > 0:
                out.append(heading + _verbatim_excerpt(self.previous_reply, room))

        # Reserve the actual rendered cost, including headings, names and file pointers.
        # Prioritise rules before applying the count cap; busy teams must not push an
        # early constraint out of the prompt merely by delivering many outputs.
        entries = self.entries()
        ranked = sorted(range(len(entries)), key=lambda i: (
            entries[i].get("kind") not in AGENT_KINDS, -i))
        chosen = []
        for i in ranked:
            candidate = sorted(chosen + [i])
            block = self._render_entries([entries[j] for j in candidate], v)
            if len("\n".join(out + block + ["\n" + _HOW_TO_USE])) <= RENDER_CHARS:
                chosen = candidate
            if len(chosen) >= RENDER_MAX_ENTRIES:
                break
        out.extend(self._render_entries([entries[j] for j in chosen], v))
        out.append("\n" + _HOW_TO_USE)
        return "\n".join(out)

    @staticmethod
    def _render_entries(entries: list[dict], v: str) -> list[str]:
        out = []
        for kind_group, title in (
            (("assignment",), _KIND_TITLES["assignment"]),
            (("decision", "constraint"), _KIND_TITLES["decision"]),
            (("output",), _KIND_TITLES["output"]),
            (("open_question",), _KIND_TITLES["open_question"]),
        ):
            rows = [e for e in entries if e.get("kind") in kind_group]
            if not rows:
                continue
            lines = []
            for e in rows:
                mark = " [earlier request]" if e.get("earlier") else ""
                if e.get("kind") == "assignment":
                    to = e.get("to") or "someone"
                    mine = " ← you" if v and v in to.lower() else ""
                    lines.append(f"- {e['by']} → {to}{mine}: {e['text']}{mark}")
                elif e.get("kind") == "output":
                    files = e.get("files") or []
                    tail = f" [files: {', '.join(files)}]" if files else ""
                    lines.append(f"- {e['by']}: {e['text']}{tail}{mark}")
                else:
                    lines.append(f"- {e['by']}: {e['text']}{mark}")
            out.append(f"\n{title}:\n" + "\n".join(lines))

        return out

    def render_for_external(self, viewer: str = "") -> str:
        """What a hired third-party agent is allowed to see.

        A rented agent is contained by design: its own department's memory, its own
        past work, nothing company-wide (see ExternalAgentAdapter). The job file has
        to respect that boundary or renting an agent becomes the way around it. So it
        gets the rules its work must obey and its own brief - not the founder's raw
        message, which can carry anything, and not other teams' findings.
        """
        rows = [e for e in self.entries() if e.get("kind") in ("decision", "constraint")]
        v = (viewer or "").strip().lower()
        mine = [
            e for e in self.entries()
            if e.get("kind") == "assignment" and v and v in (e.get("to") or "").lower()
        ]
        if not rows and not mine:
            return ""
        out = ["RULES FOR THIS JOB (decided by the team you are working for):"]
        out += [f"- {e['text']}" for e in rows] or ["- (none recorded)"]
        if mine:
            out.append("\nYOUR BRIEF: " + mine[-1]["text"])
        return "\n".join(out)

    def decisions_text(self) -> str:
        """The decisions made while doing this job, as plain text for long-term
        memory capture. Assignments and outputs are deliberately left out: who did
        what today is not a standing fact about the company."""
        rows = [
            e for e in self.entries()
            if e.get("kind") in ("decision", "constraint") and not e.get("carried")
        ]
        if not rows:
            return ""
        lines = "\n".join(f"- {e['by']}: {e['text']}" for e in rows)
        return f"Decisions made while working on \"{self.request[:200]}\":\n{lines}"

    # ── Persistence (assistant message metadata) ──────────────────────────────

    def to_persist(self) -> dict:
        """What later turns of this conversation should still see.

        Assignments are dropped: who was handed which piece is spent once the work is
        done, while the decisions behind it and what exists are what a follow-up needs.
        """
        keep = [
            {k: v for k, v in e.items() if k in ("kind", "by", "text", "files", "ask")}
            for e in self.entries()
            if e.get("kind") != "assignment"
        ]
        for e in keep:
            e.setdefault("ask", self.request[:140])
        ranked = sorted(range(len(keep)), key=lambda i: (
            keep[i].get("kind") not in AGENT_KINDS, -i))[:PERSIST_MAX]
        data = {"v": 1, "entries": [keep[i] for i in sorted(ranked)]}
        if self._auto_brief:
            data["auto_brief"] = brief_snapshot(self._auto_brief)
        return data

    @staticmethod
    def latest_persisted(history: list[dict], *, look_back: int = 12) -> dict | None:
        """The most recent job file stored on a chat message, or None.

        Bounded on purpose: a job file from twenty messages ago is a different piece of
        work, and carrying it forward would apply one request's rules to another.
        """
        for m in reversed((history or [])[-look_back:]):
            data = (m.get("metadata") or {}).get("job_file")
            if isinstance(data, dict) and (data.get("entries") or data.get("auto_brief")):
                return data
        return None
