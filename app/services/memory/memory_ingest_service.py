"""
Unified memory ingest - one extraction per turn, three memories fed.

Capture used to depend on Alex choosing to call record_decision / record_observation, so a
real decision could slip by unrecorded. This runs in the background on every substantive
turn and captures reliably, without a keyword trigger: a single LLM pass reads the turn and
returns the named entities+relationships (knowledge graph), any consequential decisions, and
any trackable facts/events (temporal) - each written to its own store. One call, not three,
which matters when the fast model's daily budget is finite.

Strict by design: most turns yield nothing for decisions/observations, and that's correct -
only a genuine consequential choice becomes a decision, only a fact worth watching over time
becomes an observation. Nothing is inferred that the turn doesn't actually say, and a
near-duplicate decision is skipped rather than piled up.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.company.company_clock import local_now

log = get_logger(__name__)

_SYS = (
    "Read the text and extract structured memory. Capture ONLY what the text actually "
    "states - never infer facts that aren't there. Return four lists (any may be empty):\n"
    "WHO SAID IT DECIDES WHAT IT IS. A conversation turn has the founder's words (lines "
    "starting 'Q:' or 'User:') and the assistant's reply ('A:'). What the founder states "
    "about their own business is fact. The assistant's reply is a CLAIM: take a fact from it "
    "only when it reports something it looked up or did - a number from a report, a result "
    "a tool returned. Its advice, reassurance, estimates, projections, examples and "
    "descriptions of how things usually work are not facts about this company, however "
    "confidently worded. That includes what the assistant says about this company itself - "
    "its security, policies, prices, certifications, capabilities: if only the assistant "
    "said it, it is the assistant's belief, and the only way it becomes a fact is the "
    "founder saying it. And a decision is only one the founder made or approved - the "
    "assistant suggesting, planning or describing a change is not a decision.\n"
    '- "entities": concrete named things (company, client, person, competitor, product, '
    "deliverable, goal, decision) with a short lowercase \"type\". EVERY named person gets "
    "an entity, including ones mentioned only in passing - a person dropped here is a person "
    "the company no longer knows about.\n"
    '- "relationships": links between two of those entities as {source, relation, target}, '
    "relation a short verb phrase (is_client_of, wrote, competes_with, owns, works_on).\n"
    "  When the text describes who works under whom, keep the chain intact: record the "
    "person-to-person link (reports_to / manages) AND each person's own link to what they "
    "handle. Never shortcut a senior person straight to a junior person's area - "
    "'Parker leads, Kai runs Meta ads' is parker→manages→kai plus kai→runs→meta ads, "
    "NOT parker→manages→meta ads, which erases Kai.\n"
    '- "decisions": ONLY a genuine consequential choice that was made - a direction chosen, '
    "a strategy locked, something explicitly ruled out. Each {summary, decision, rationale}. "
    "Routine tasks, drafts and questions are NOT decisions. Usually empty.\n"
    '- "observations": ONLY a fact or event worth tracking over time - a competitor price, a '
    "metric as-of-now, a recurring ask. Each {subject, detail, kind:'fact'|'event', date}. "
    "Usually empty.\n"
    '  "date" is optional and ONLY for something that happens on a specific day the text '
    "actually pins down - a launch, a deadline, a meeting, a review, a renewal, a trip. "
    "Resolve it against TODAY (given below) into YYYY-MM-DD, including relative wording "
    "('next Tuesday', 'end of the month', 'in three weeks'). If the text does not pin a day, "
    "omit the field - never guess one, and never date a fact that simply is the case.\n"
    'Return ONLY JSON: {"entities":[],"relationships":[],"decisions":[],"observations":[]}'
)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: Added when the text is an inbound email rather than a conversation turn.
#:
#: Most of a mailbox is not correspondence, and reading it as if it were fills the graph
#: with the senders of newsletters, receipts, job alerts and monitoring mail. Measured on the
#: live mailbox: the first twenty messages produced cards for Indeed, The Washington Post,
#: Groww Digest, Uber Receipts and Rolls-Royce - none of them anybody the company knows, all
#: of them thereafter competing with real clients for Alex's attention.
#:
#: The judgement is left to the model rather than to a sender list or a "noreply" match. The
#: distinction is about what the message IS - one party writing to another, versus a system
#: broadcasting to a list - and a rule made of string matches gets it wrong in both
#: directions: real client mail routed through a tool looks automated, and a marketing blast
#: from a founder's own address looks personal.
_EMAIL_ONLY_CORRESPONDENCE = (
    'Also return "correspondence": true or false.\n'
    "THE TEST IS WHETHER A HUMAN COMPOSED THIS MESSAGE. Someone sat down, decided what to "
    "say, and wrote it in their own words to a particular person.\n"
    "TRUE for that: a client, a colleague, a supplier, a candidate. It stays true when a "
    "tool carried it (a project tool, a helpdesk, a shared inbox) - what matters is that a "
    "person wrote the words, not how they were delivered.\n"
    "FALSE when software produced the message from a template and an event, no matter how "
    "specifically it is about us. A receipt for our own purchase, an alert about our own "
    "server, a security notice on our own account and a statement for our own bank account "
    "are all ABOUT us and still written by nobody - there is no person on the other end who "
    "chose those words or would read a reply. Equally false when written once and sent to "
    "everyone: a newsletter, a promotion, a job alert, a policy update, a product or company "
    "announcement, an automated digest. Being addressed by name or sounding friendly does "
    "not make a person the author.\n"
    "The question is never whether the message matters - an invoice may matter a great deal. "
    "It is whether there is a person here for the company to know. Recording the rest would "
    "be recording who mails us rather than who we work with.\n"
    "When correspondence is false, return empty lists for everything else - nothing in a "
    "broadcast is a fact about this company.\n\n"
    'Also return "commitments": what this message PROMISES, as a list of '
    '{who, what, due, direction}.\n'
    "A COMMITMENT IS SOMEBODY BINDING THEMSELVES, not somebody being asked. \"I'll send the "
    "invoice\", \"we'll have it ready Friday\", \"let me check and get back to you\" - the "
    "person writing has taken it on. Mark direction 'ours' for those. Use 'theirs' ONLY when "
    "the writer reports that the other side has ALREADY agreed to something (\"Rachel "
    "confirmed she'll send the logo tomorrow\").\n"
    "AN INSTRUCTION OR REQUEST IS NOT A COMMITMENT. \"Please change the cells to blue\", "
    "\"could you clarify these\", \"leave the capitalisation as it is\" are things one side "
    "WANTS - nobody has promised them, and recording them puts words in the recipient's "
    "mouth and then chases them for it. If the sentence is an ask rather than an undertaking, "
    "leave it out.\n"
    '"who" is the name as written. "due" only when a day is actually stated - resolve it '
    "against TODAY into YYYY-MM-DD, and omit it entirely rather than inventing one; most "
    "promises carry no date and that is normal.\n"
    "NOT commitments: work already finished (\"I have hidden the option\"), a question, an "
    "opinion, a plan nobody committed to, or a pleasantry (\"looking forward to it\"). If "
    "the message reports what was DONE, that is not a promise - it is the opposite, and "
    "recording it would chase somebody for work they have already delivered."
)


class MemoryIngestService:

    def __init__(self):
        from app.repositories.graph_repository import GraphRepository
        from app.repositories.decision_repository import DecisionRepository
        from app.repositories.temporal_repository import TemporalRepository
        from app.repositories.commitment_repository import CommitmentRepository
        self._graph = GraphRepository()
        self._decisions = DecisionRepository()
        self._temporal = TemporalRepository()
        self._commitments = CommitmentRepository()

    def ingest(self, company_id: str, text: str, *, source: str = "conversation") -> dict:
        text = (text or "").strip()
        if len(text) < 40:
            return {}
        parsed = self._extract(text, company_id=company_id)
        if not parsed:
            return {}

        counts = {"entities": 0, "edges": 0, "decisions": 0, "observations": 0}

        # 1. Knowledge graph.
        node_by_name: dict[str, dict] = {}
        for e in (parsed.get("entities") or []):
            nm = (e.get("name") or "").strip()
            if not nm:
                continue
            node = self._graph.resolve_or_create_entity(company_id, e.get("type") or "thing", nm)
            if node:
                node_by_name[nm.lower()] = node
                counts["entities"] += 1
        for r in (parsed.get("relationships") or []):
            s = node_by_name.get((r.get("source") or "").strip().lower())
            d = node_by_name.get((r.get("target") or "").strip().lower())
            rel = (r.get("relation") or "").strip()
            if s and d and rel:
                self._graph.add_edge(company_id, s["id"], rel, d["id"], source=source)
                counts["edges"] += 1

        # 2. Decisions - skip a near-duplicate of one already recorded.
        for dec in (parsed.get("decisions") or []):
            summary = (dec.get("summary") or "").strip()
            decision = (dec.get("decision") or "").strip()
            if not summary or not decision or self._decision_exists(company_id, summary):
                continue
            self._decisions.record(company_id, summary, decision,
                                   rationale=(dec.get("rationale") or "").strip() or None,
                                   decided_by="auto-captured")
            counts["decisions"] += 1

        # 3. Observations (temporal timeline).
        for obs in (parsed.get("observations") or []):
            subject = (obs.get("subject") or "").strip()
            detail = (obs.get("detail") or "").strip()
            if not subject or not detail:
                continue
            # A dated event is stamped with the day it HAPPENS, not the day it was
            # mentioned - that's what makes it findable later as "landing soon" rather
            # than something only a keyword search would ever surface again.
            when = (obs.get("date") or "").strip()
            observed_at = f"{when}T00:00:00+00:00" if _DATE_RE.match(when) else None
            kind = obs.get("kind") or "fact"
            if observed_at and kind != "event":
                kind = "event"
            self._temporal.record(company_id, subject, detail,
                                  kind=kind, observed_at=observed_at, source=source)
            counts["observations"] += 1

        return counts

    def ingest_email(self, company_id: str, text: str, *, sender_email: str,
                     sender_name: str = "", thread_id: str = "",
                     thread_identifies: bool = False, source: str = "email",
                     source_ref: dict | None = None) -> dict:
        """Read one inbound message into memory, filed under the person who sent it.

        Differs from `ingest` in the one way that matters: THE SENDER IS KNOWN BEFORE THE
        TEXT IS READ. Their address came with the message, so their card is resolved by
        address - certain - and the extraction's own mention of them is bound to that card
        rather than looked up by name. Everyone else the message names has no address, so
        they are resolved by name as usual, but flagged `external` so a client's "Reese"
        can never land on our SEO specialist's card.
        """
        text = (text or "").strip()
        if not (company_id and sender_email and len(text) >= 40):
            return {}

        # US, writing on a thread the client can see. A message from one of our own addresses
        # must not open a card for a stranger who happens to be the founder: the address is
        # already known to be ours, so this is a fact, not a name guess.
        if self._is_us(company_id, sender_email):
            return self.ingest(company_id, text, source=source)

        # WHAT THIS THREAD ALREADY OWES, put in front of the model with the message. A
        # promise is made in one email and kept in a later one on the same thread, so the
        # evidence that closes it arrives here and nowhere else - and asking in the same
        # call costs nothing, where a separate pass over open commitments would re-read
        # every message to find the one that mattered.
        open_items = self._open_for_thread(company_id, thread_id)
        extra = _EMAIL_ONLY_CORRESPONDENCE
        if open_items:
            listing = "\n".join(f"  [{i}] {c['description']}"
                                for i, c in enumerate(open_items))
            extra += (
                "\n\nThese promises are already open on this conversation:\n" + listing +
                '\nReturn "settled": the numbers of any the message shows have now been '
                "DONE - the writer reporting they finished it, or the other side confirming "
                "they received it. Progress is not completion (\"still working on it\", "
                "\"almost there\") and neither is repeating the promise. An empty list is "
                "the normal answer; closing something that is still outstanding is worse "
                "than leaving it open, because nobody looks at it again."
            )

        parsed = self._extract(text, extra=extra, company_id=company_id)
        if parsed and open_items:
            self._settle(company_id, open_items, parsed.get("settled") or [])
        if not parsed or parsed.get("correspondence") is False:
            # Bulk mail. Nothing is recorded and nothing is filed under a sender, so the
            # graph does not fill with the companies whose newsletters we happen to get.
            # The verdict is returned rather than only acted on - see ingest_email's caller,
            # which writes it beside the message so nothing downstream has to decide again.
            return {"correspondence": False}

        person = self._graph.resolve_person(company_id, sender_email, name=sender_name,
                                            thread_id=thread_id,
                                            thread_identifies=thread_identifies)

        counts = {"entities": 0, "edges": 0, "decisions": 0, "observations": 0}
        node_by_name: dict[str, dict] = {}
        if person:
            counts["entities"] += 1
            # Every way this message refers to its own sender points at the one card: the
            # name they signed, and the name the card carries. Without this the extraction's
            # "Rachel" would be name-resolved and could pick up a different Rachel entirely.
            #
            # INCLUDING THE NAME WITHOUT THE TOOL'S DECORATION. A display name of
            # "Rustam (Basecamp)" says who wrote it and by what route; the body says
            # "Rustam", and only the body is what the extraction sees. Left unbound the two
            # became separate cards - one holding nine addresses and no story, the other
            # twenty-three relationships and no way to reply - which is the same person torn
            # in half. The parenthetical is the route, never part of a person's name.
            for key in self._sender_keys(sender_name, person.get("name") or ""):
                node_by_name[key] = person

        # And everyone else already writing in this conversation. A message naming a
        # colleague is naming somebody the thread already knows, so the mention lands on
        # their card instead of opening a second one - the same participant evidence that
        # lets a fresh reply address join the person it belongs to.
        if thread_identifies and thread_id:
            for other in self._graph.people_in_thread(company_id, thread_id):
                for key in self._sender_keys(other.get("name") or ""):
                    node_by_name.setdefault(key, other)

        for e in (parsed.get("entities") or []):
            nm = (e.get("name") or "").strip()
            if not nm or nm.lower() in node_by_name:
                continue
            node = self._graph.resolve_or_create_entity(
                company_id, e.get("type") or "thing", nm, external=True)
            if node:
                node_by_name[nm.lower()] = node
                counts["entities"] += 1

        for r in (parsed.get("relationships") or []):
            s = node_by_name.get((r.get("source") or "").strip().lower())
            d = node_by_name.get((r.get("target") or "").strip().lower())
            rel = (r.get("relation") or "").strip()
            if s and d and rel:
                # WHERE THIS CAME FROM travels with the link. A founder reading "Rachel
                # wants the Vercel migration" has no way to check it, and a claim nobody
                # can check is one they either take on faith or ignore - both worse than a
                # line saying which email said so and when.
                self._graph.add_edge(company_id, s["id"], rel, d["id"], source=source,
                                     attributes=source_ref or None)
                counts["edges"] += 1

        for dec in (parsed.get("decisions") or []):
            summary = (dec.get("summary") or "").strip()
            decision = (dec.get("decision") or "").strip()
            if not summary or not decision or self._decision_exists(company_id, summary):
                continue
            self._decisions.record(company_id, summary, decision,
                                   rationale=(dec.get("rationale") or "").strip() or None,
                                   decided_by=sender_name or sender_email)
            counts["decisions"] += 1

        for obs in (parsed.get("observations") or []):
            subject = (obs.get("subject") or "").strip()
            detail = (obs.get("detail") or "").strip()
            if not subject or not detail:
                continue
            when = (obs.get("date") or "").strip()
            observed_at = f"{when}T00:00:00+00:00" if _DATE_RE.match(when) else None
            kind = obs.get("kind") or "fact"
            if observed_at and kind != "event":
                kind = "event"
            self._temporal.record(company_id, subject, detail,
                                  kind=kind, observed_at=observed_at, source=source)
            counts["observations"] += 1

        counts["commitments"] = self._record_commitments(
            company_id, parsed.get("commitments") or [],
            who_wrote=sender_name or sender_email, thread_id=thread_id)
        counts["correspondence"] = True
        return counts

    def _open_for_thread(self, company_id: str, thread_id: str) -> list[dict]:
        """Open promises made on this conversation, or []."""
        tid = (thread_id or "").strip()
        if not tid:
            return []
        try:
            rows = self._commitments.get_open(company_id, limit=200) or []
        except Exception as e:
            log.debug(f"open commitments lookup failed: {e}")
            return []
        return [r for r in rows if str(r.get("thread_id") or "") == tid][:10]

    def _settle(self, company_id: str, open_items: list[dict], settled) -> int:
        """Close the promises this message showed were kept.

        Indices rather than text, because the model returning a description would return a
        PARAPHRASE, and matching a paraphrase back to a row means guessing which promise was
        meant - the one operation this file exists to avoid. An index either names a row that
        was handed over or it does not.
        """
        if not isinstance(settled, list):
            return 0
        done = 0
        for raw in settled[:10]:
            try:
                idx = int(raw)
            except (TypeError, ValueError):
                continue
            if not (0 <= idx < len(open_items)):
                continue
            row = open_items[idx]
            try:
                self._commitments.resolve(row["id"], company_id, "done")
                log.info(f"commitment closed by later mail: "
                         f"{str(row.get('description'))[:70]}")
                done += 1
            except Exception as e:
                log.debug(f"commitment resolve failed: {e}")
        return done

    def _record_commitments(self, company_id: str, items: list, *, who_wrote: str,
                            thread_id: str = "") -> int:
        """Put what a message promised on the follow-up list.

        THE PROMISES WERE ALREADY IN THE MAIL and nobody was writing them down. `commitments`
        held zero rows across 122 messages, because the only way in was Alex choosing to call
        track_commitment mid-conversation - so "I'll double-check the source file and let you
        know" was read, understood, answered, and forgotten. This rides on the extraction the
        ingest already pays for: one more field, no extra call.

        Stored with WHO owes it, because the two directions need opposite handling - work we
        owe a client is ours to chase ourselves, work they owe us is something to ask about.
        """
        # ALREADY ON THE LIST? A message can be read again - a re-ingest, a retry, a thread
        # re-processed after a fix - and each pass produced another copy of the same promise.
        # Ten rows appeared where four were meant, all open, all chaseable. Compared on the
        # text because that is what a founder reads: two rows saying the same sentence are
        # one commitment however they arrived.
        try:
            existing = {str(r.get("description") or "").strip().lower()
                        for r in (self._commitments.get_open(company_id, limit=200) or [])}
        except Exception as e:
            log.debug(f"commitment dedupe lookup failed: {e}")
            existing = set()

        made = 0
        for c in items:
            what = str((c or {}).get("what") or "").strip()
            if not what or len(what) < 8:
                continue
            who = str(c.get("who") or "").strip() or who_wrote
            due = str(c.get("due") or "").strip()
            direction = str(c.get("direction") or "").strip().lower()
            description = f"{who}: {what}" if who else what
            if description.strip().lower() in existing:
                continue
            existing.add(description.strip().lower())
            # The owner string is what a founder reads in a list of open items, so it names
            # the person rather than a side: "waiting on Rachel" beats "theirs".
            owner = who if direction == "theirs" else (who or "us")
            try:
                self._commitments.add(
                    company_id, description,
                    owner=owner[:80],
                    due_date=due if _DATE_RE.match(due) else None,
                    thread_id=thread_id or None,
                    source=f"email from {who_wrote}"[:500])
                made += 1
            except Exception as e:
                log.debug(f"commitment record failed: {e}")
        return made

    def judge_correspondence(self, text: str) -> bool | None:
        """Did a person write this, or did software send it? None if it could not be judged.

        Asks ONLY that question, with the same wording the ingest uses - a second phrasing
        would drift from the first, and the two would disagree about the same message. Used
        for mail already read into memory before the verdict was being kept, where re-running
        the full extraction would spend an entity walk to recover one boolean.
        """
        text = (text or "").strip()
        if len(text) < 40:
            return None
        # The envelope stays exactly as the extractor expects - "correspondence" plus the
        # four lists, empty. Asking for the flag on its own produced valid JSON that the
        # extractor rejected as malformed, retried, and finally gave up on, so a judgement
        # the model had made correctly came back as "could not tell".
        out = self._extract(
            text[:2500],
            extra=(_EMAIL_ONLY_CORRESPONDENCE +
                   "\n\nFOR THIS CALL only the correspondence verdict is wanted. Still "
                   'return the full object - {"correspondence":..., "entities":[], '
                   '"relationships":[], "decisions":[], "observations":[], '
                   '"commitments":[]} - with every list empty.'))
        if not isinstance(out, dict) or "correspondence" not in out:
            return None
        return bool(out.get("correspondence"))

    @staticmethod
    def _sender_keys(*names: str) -> set[str]:
        """Every spelling of the sender's name the extraction might come back with.

        Only ONE transformation, and it removes what a tool added rather than guessing at
        what a person is called: a trailing parenthetical. "Rustam (Basecamp)" yields
        "rustam (basecamp)" and "rustam". Nothing splits on spaces, takes a first name, or
        strips a surname - those invent shorter names that belong to other people, which is
        the merge this whole path exists to prevent.
        """
        keys: set[str] = set()
        for n in names:
            n = (n or "").strip()
            if not n:
                continue
            keys.add(n.lower())
            if n.endswith(")") and "(" in n:
                bare = n[:n.rindex("(")].strip()
                if bare:
                    keys.add(bare.lower())
        return keys

    @staticmethod
    def _is_us(company_id: str, address: str) -> bool:
        """Whether this address is one of ours.

        Asks the list the reply path already maintains - the same answer used to decide
        which address mail may be sent FROM. Reusing it means "who are we" is defined once:
        a second list would drift, and the drift would show up as the founder appearing in
        the graph as an outsider.
        """
        addr = (address or "").strip().lower()
        if not addr:
            return False
        try:
            from app.services.inbox.reply_identity_service import ReplyIdentityService
            # connected_only=False: revoking a token does not make the founder's own
            # address a stranger's, and treating it as one files them in their own
            # graph as an outsider.
            return addr in {a.lower() for a in ReplyIdentityService().known_addresses(
                company_id, connected_only=False)}
        except Exception as e:
            log.debug(f"ingest: own-address check skipped: {e}")
            return False

    def _decision_exists(self, company_id: str, summary: str) -> bool:
        try:
            hits = self._decisions.recall(company_id, summary, limit=1)
            # recall returns match rows with 'similarity' when semantic; a very close hit
            # means it's already on record.
            return bool(hits) and float(hits[0].get("similarity") or 0) > 0.9
        except Exception:
            return False

    def _extract(self, text: str, *, extra: str = "", company_id: str | None = None) -> dict:
        from app.agents.ceo.agent import _llm_call, GROQ_MODEL
        # Today is part of the instruction, not the content - without it a relative date
        # ("next Tuesday", "in three weeks") can't be resolved and the event is lost.
        #
        # THE WEEKDAY IS GIVEN, NOT LEFT TO BE WORKED OUT. A bare ISO date makes the model
        # do calendar arithmetic before it can read "next Tuesday", and it quietly gets it
        # wrong: measured on Thursday 20 Aug 2026, "next Tuesday" came back as the 24th - a
        # Monday. Nothing downstream can catch that, because a plausible date is exactly
        # what a wrong one looks like. Naming the day costs nothing and removes the step.
        #
        # In the company's own timezone, for the same reason a UTC clock put a 3am IST
        # meeting on the wrong day: after 5:30pm IST, UTC is still yesterday.
        now_local = local_now(company_id) if company_id else datetime.now(timezone.utc)
        # THE CALENDAR IS SUPPLIED, NOT COMPUTED. Naming the weekday was not enough:
        # told "TODAY is Thursday 20 August 2026", the model still answered the 27th for
        # "next Tuesday" - it adds seven days rather than looking for a Tuesday. Relative
        # dates are most of what arrives in mail ("this Friday", "in two weeks"), and a
        # wrong one is indistinguishable from a right one downstream: it books, it
        # reminds, and nobody finds out until the meeting is missed.
        #
        # So the next fortnight is listed with its dates and the model looks the answer up
        # instead of deriving it. This is a table of facts, not worked examples - it
        # teaches nothing about how to answer, it just removes the arithmetic.
        _days = [f"{now_local + timedelta(days=n):%A %d %B %Y}" for n in range(15)]
        _cal = ("TODAY is " + _days[0] + ".\nThe dates that follow it are:\n"
                + "\n".join(_days[1:])
                + "\nWhen a message names a weekday, the date you give MUST be the "
                  "one listed against that weekday above. Check it before you answer.")
        system = f"{_SYS}\n\n{_cal}"
        if extra:
            system = f"{system}\n\n{extra}"
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": text[:4000]}]
        # Groq first (fast, clean JSON); fall back to the primary reasoning model with a
        # bigger budget when Groq's daily cap is hit, so capture never silently stops.
        for attempt in (
            lambda: _llm_call(False, model=GROQ_MODEL, messages=msgs, temperature=0, max_tokens=1000),
            lambda: _llm_call(True, provider_override="cerebras", messages=msgs,
                              temperature=0, max_tokens=1600),
        ):
            try:
                resp = attempt()
                raw = (resp.choices[0].message.content or "").strip()
                m = re.search(r"\{.*\}", raw, re.S)
                data = json.loads(m.group(0)) if m else {}
                if isinstance(data, dict) and any(
                    k in data for k in ("entities", "relationships", "decisions", "observations")):
                    return data
            except Exception as e:
                log.debug(f"memory ingest extract attempt failed: {e}")
        return {}
