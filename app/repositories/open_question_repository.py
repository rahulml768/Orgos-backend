from datetime import datetime, timedelta, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

#: A question nobody answered in this long has been overtaken by events. Still asking on
#: day nine is nagging, and it makes every other thing Alex raises easier to ignore.
DEFAULT_MAX_AGE_DAYS = 7


class OpenQuestionRepository(BaseRepository):
    """What Alex asked and is still waiting to hear back on.

    The mirror of `commitments`: that table is what WE owe, this is what we are waiting on
    FROM the founder. Alex could already ask a question unprompted - the meeting follow-up -
    but had nowhere to remember having asked, so a founder who meant to reply later was
    never asked again.
    """

    def __init__(self):
        super().__init__("open_questions")

    def ask(self, company_id: str, question: str, *, subject_kind: str = "meeting",
            subject_id: str | None = None, subject_label: str | None = None,
            refs: dict | None = None) -> dict | None:
        """Record having asked. `refs` is where it was asked, keyed by platform:

            {"slack":    {"channel_id": "C1",          "thread_id": "1700.2"},
             "whatsapp": {"channel_id": "919876543210", "thread_id": "wamid.X"}}

        One question, several places it can be answered - the same nudge goes to Slack and
        to a phone, and either reply has to close the same row. Keying by platform is what
        lets a lookup stay a single containment match instead of a column per platform.
        """
        record = {k: v for k, v in {
            "company_id": company_id,
            "question": (question or "").strip()[:2000],
            "subject_kind": subject_kind,
            "subject_id": subject_id,
            "subject_label": (subject_label or "")[:300] or None,
            "channel_ref": {k: v for k, v in (refs or {}).items() if v} or None,
        }.items() if v is not None}
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            # The unique index doing its job: we already have an open question about this
            # meeting. Asking twice is the nagging this table exists to prevent.
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                log.info(f"open question about {subject_kind}:{subject_id} already recorded")
                return None
            log.warning(f"open question could not be recorded: {e}")
            return None

    def unanswered(self, company_id: str, *, max_age_days: int = DEFAULT_MAX_AGE_DAYS,
                   limit: int = 5) -> list:
        """What we're still waiting on, newest first. Aged-out rows are left in place -
        they are a record of having asked, just no longer something to raise."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).isoformat()
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .is_("answered_at", "null")
                    .gte("asked_at", cutoff)
                    .order("asked_at", desc=True)
                    .limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"open questions unreadable: {e}")
            return []

    def answer(self, question_id: str, company_id: str, answer: str = "") -> dict | None:
        try:
            res = (self._db.table(self._table)
                   .update({"answered_at": datetime.now(timezone.utc).isoformat(),
                            "answer": (answer or "").strip()[:4000] or None})
                   .eq("id", question_id).eq("company_id", company_id)
                   .is_("answered_at", "null")
                   .execute())
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"open question could not be closed: {e}")
            return None

    def reopen(self, question_id: str, company_id: str,
               question: str | None = None) -> dict | None:
        """Put a question back, because the reply did not actually answer it.

        Needed because closing and understanding are two different steps, and the close
        happens first on purpose - a slow handler must not lose the fact that the founder
        replied. So "yes" to "which address should I reply from?" closes the question, and
        the handler then finds there is no address in it.

        Without this that is permanent, not just unhelpful: the unique index on
        (company_id, subject_kind, subject_id) carries no "still open" predicate, so the
        answered row holds its key forever and `ask` can never insert again. The founder is
        never asked, the address is never known, and every customer email to that mailbox
        waits on nobody.

        `question` rewrites the wording. Re-asking the same sentence that just produced
        "yes" would produce "yes" again - the re-ask has to say what was missing.
        """
        fields: dict = {"answered_at": None, "answer": None}
        if question:
            fields["question"] = question.strip()[:2000]
        try:
            res = (self._db.table(self._table).update(fields)
                   .eq("id", question_id).eq("company_id", company_id)
                   .execute())
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"open question could not be reopened: {e}")
            return None

    def find_open_for_channel(self, platform: str, channel_id: str,
                              subject_kind: str) -> dict | None:
        """The newest unanswered question of one kind asked in this channel, ignoring thread.

        A LOOSER MATCH, AND ONLY WHERE THE THREAD CANNOT BE RELIED ON. `find_open_for_ref`
        needs the message being replied to, which is right for a question that arrived among
        others - the reply says which one it answers. It is wrong for the case where we just
        asked and are waiting: on WhatsApp almost nobody long-presses to reply, they type,
        and a typed answer carries no thread at all.

        Narrowed by `subject_kind` for exactly that reason. Matching any open question on a
        channel would let "yes" land on whichever one happened to be oldest; matching one
        kind means the caller has already established what it is waiting for.
        """
        if not (platform and channel_id and subject_kind):
            return None
        try:
            rows = (self._db.table(self._table).select("*")
                    .is_("answered_at", "null")
                    .eq("subject_kind", subject_kind)
                    .contains("channel_ref", {platform: {"channel_id": channel_id}})
                    .order("asked_at", desc=True).limit(1).execute()).data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"open question channel lookup failed: {e}")
            return None

    def find_open_for_ref(self, platform: str, channel_id: str,
                          thread_id: str) -> dict | None:
        """Which unanswered question was asked right here, if any.

        "Here" is a Slack thread or the WhatsApp message being replied to - the same shape
        either way, which is the point: the gateway asks this without knowing which
        platform it is holding.

        Deliberately NOT scoped to a company: the caller is a public webhook that has a
        platform id and nothing else.
        """
        if not (platform and channel_id and thread_id):
            return None
        try:
            rows = (self._db.table(self._table).select("*")
                    .is_("answered_at", "null")
                    .contains("channel_ref",
                              {platform: {"channel_id": channel_id,
                                          "thread_id": thread_id}})
                    .limit(1).execute()).data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"open question ref lookup failed: {e}")
            return None
