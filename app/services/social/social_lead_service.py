"""Turn the comments the sweep already judged into leads sales can work.

The loading and writing half of the pair; every judgement is made in
`social_lead_intent`, which has no database in it and can be read on its own. This file
only knows how to fetch interactions, hand each to that module, and record what came
back.

WHAT WAS ALREADY THERE. The sweep has tagged comments `buying_interest` since migration
089 and written the tag to `social_interactions.tags`. Nothing ever read it. So the gap
this closes is not classification - that works - it is that the classification went into a
table and stopped there, the same shape of gap as a state written that nothing updates.

WHAT IT REFUSES TO DO. It does not create a lead for every interested comment. Interest
without a contact detail is left on the interaction as a signal, because a lead nobody can
reach is not a lead: sales cannot act on it, and counting it drags down every ratio the
funnel reports. The line is drawn in `social_lead_intent.read_interaction`, once, so both
halves of this feature cannot disagree about it.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.social.social_lead_intent import (
    contact_request_message,
    read_interaction,
    should_ask_for_contact,
)

log = get_logger(__name__)

#: How many unlinked interactions one pass will look at. A sweep that has been off for a
#: week should not open a thousand leads in one go without anyone seeing it happen.
MAX_PER_PASS = 50

#: How many contact-request DMs one pass may send. These go out unattended to people who
#: did not ask to be messaged, so the cap is the thing standing between a misfiring
#: classifier and a hundred strangers hearing from us in one morning. Same reasoning, and
#: deliberately the same number, as MAX_AUTO_REPLIES in the comment sweep.
MAX_CONTACT_DMS_PER_PASS = 15

#: Written onto the interaction once we have asked, and read back before asking again.
#: A tag rather than a column: `tags` already exists, is already how this table records
#: what it made of an interaction, and needs no migration.
CONTACT_REQUESTED_TAG = "contact_requested"


class SocialLeadService:
    """Reads interactions for one company and links the ones that earned a lead."""

    def __init__(self, company_id: str) -> None:
        self.company_id = company_id

    # ── reading ──────────────────────────────────────────────────────────────

    def _unlinked(self, limit: int) -> list[dict]:
        """Interactions with no lead yet, newest first.

        `lead_id is null` is the whole cursor - once an interaction is linked it never
        comes back, which is what makes this safe to run on every sweep. Filtering on the
        tag is done in Python rather than SQL because `tags` is an array and the pure
        module owns what counts as interest; asking Postgres would put that rule in two
        places.
        """
        try:
            from app.db.client import supabase

            return (supabase.table("social_interactions")
                    .select("id,platform,kind,external_id,post_id,author,text,tags,"
                            "sentiment,reply,created_at")
                    .eq("company_id", self.company_id)
                    .is_("lead_id", "null")
                    .order("created_at", desc=True)
                    .limit(limit).execute().data) or []
        except Exception as e:
            # Pre-migration-111 workspaces have no lead_id column. Nothing to link yet.
            log.debug(f"unlinked interactions unavailable: {e}")
            return []

    # ── writing ──────────────────────────────────────────────────────────────

    def _attach(self, interaction_id: str, lead_id: str) -> bool:
        try:
            from app.db.client import supabase

            supabase.table("social_interactions").update({"lead_id": lead_id}) \
                .eq("company_id", self.company_id).eq("id", interaction_id).execute()
            return True
        except Exception as e:
            log.warning(f"could not attach lead to interaction {interaction_id}: {e}")
            return False

    # ── asking for a way to reach them ───────────────────────────────────────

    def _already_asked(self, platform: str, author: str, *,
                       unknown_is: bool = True) -> bool:
        """Have we ever sent this person a contact request?

        Keyed on the PERSON, not the comment. Somebody who comments on three posts is one
        person who has been asked once; keyed on the interaction they would get three DMs
        and stop reading any of them.

        `unknown_is` is the answer when we genuinely cannot tell - no author, or the
        history will not read. The two callers need opposite defaults and neither is a
        safe default for the other: asked-before guards an outbound DM, where not knowing
        must mean stay quiet, and invited guards lead creation, where not knowing must
        mean do not invent a lead. One shared default would silently be wrong for one of
        them, so it is named at each call site instead.
        """
        platform, author = (platform or "").strip(), (author or "").strip()
        if not (platform and author):
            return unknown_is
        try:
            from app.db.client import supabase

            rows = (supabase.table("social_interactions").select("id")
                    .eq("company_id", self.company_id)
                    .eq("platform", platform).eq("author", author)
                    .contains("tags", [CONTACT_REQUESTED_TAG])
                    .limit(1).execute().data) or []
            return bool(rows)
        except Exception as e:
            log.warning(f"contact-request history unreadable: {e}")
            return unknown_is

    def _mark_asked(self, interaction: dict) -> None:
        tags = list(interaction.get("tags") or [])
        if CONTACT_REQUESTED_TAG not in tags:
            tags.append(CONTACT_REQUESTED_TAG)
        try:
            from app.db.client import supabase

            supabase.table("social_interactions").update({"tags": tags}) \
                .eq("company_id", self.company_id) \
                .eq("id", interaction.get("id")).execute()
        except Exception as e:
            log.warning(f"could not mark contact request on {interaction.get('id')}: {e}")

    def ask_for_contact(self, interaction: dict, *, company_name: str = "") -> dict:
        """Send one DM asking how to reach an interested commenter.

        Marked as asked BEFORE the send is attempted. If the platform call fails halfway
        - accepted, then a timeout - we cannot tell whether it arrived, and the two wrong
        answers are not equal: staying quiet costs one lead, while asking again costs the
        person's patience and our name. So the mark is optimistic on purpose.
        """
        platform = (interaction.get("platform") or "").strip().lower()
        author = (interaction.get("author") or "").strip()
        out = {"interaction_id": interaction.get("id"), "platform": platform,
               "asked": False, "reason": ""}

        if not should_ask_for_contact(interaction):
            out["reason"] = "not an interested comment we can write to"
            return out
        if self._already_asked(platform, author):
            out["reason"] = "already asked this person"
            return out

        from app.services.social.social_comments_service import SocialCommentsService

        svc = SocialCommentsService(self.company_id)
        # Asked before sent is right when the send MIGHT have landed - accepted, then a
        # timeout - because asking twice costs more than staying quiet. It is wrong when
        # we already know it cannot land: an unconnected platform would mark the person
        # asked forever, and the day the founder connects LinkedIn every person waiting
        # for that question is silently skipped. Known-impossible is not the same as
        # might-have-worked.
        if not svc._connected(platform):
            out["reason"] = f"{platform} is not connected - nothing was sent or marked"
            return out

        self._mark_asked(interaction)
        message = contact_request_message(interaction, company_name)
        sent = svc._send_dm(platform, author, message)
        out["asked"] = bool(sent)
        out["reason"] = "asked for an email" if sent else "platform refused the DM"
        return out

    def link_one(self, interaction: dict) -> dict:
        """Read one interaction and act on the verdict.

        Returns what happened rather than a bare bool, because the three outcomes are
        genuinely different to a founder: a lead was created, a person we already knew
        said something new, or somebody is interested and unreachable.
        """
        # Did we ask this person for their details? If so, whatever they sent back is the
        # answer to our question, and it does not have to look like a buying question to
        # count - see read_interaction. Checked per person, so the reply arriving in a
        # different conversation from the comment still lands on the same history.
        invited = self._already_asked(interaction.get("platform") or "",
                                      interaction.get("author") or "",
                                      unknown_is=False)
        read = read_interaction(interaction, invited=invited)
        out = {
            "interaction_id": interaction.get("id"),
            "interested": read.interested,
            "reason": read.reason,
            "lead_id": None,
            "outcome": "ignored",
        }
        if not read.interested:
            return out
        if not read.becomes_lead:
            out["outcome"] = "signal"
            return out

        from app.repositories.lead_repository import LeadRepository

        repo = LeadRepository()
        # Whether this is a new person is decided BEFORE the write, because capture()
        # updates in place and afterwards the two cases look identical.
        fields = read.lead_fields
        existing = repo._existing_lead(
            self.company_id, fields.get("email"), fields.get("social_ref"))
        lead = repo.capture(self.company_id, fields)
        if not lead:
            out["outcome"] = "failed"
            out["reason"] = "lead could not be captured"
            return out

        out["lead_id"] = lead.get("id")
        out["outcome"] = "updated" if existing else "created"
        if lead.get("id"):
            self._attach(str(interaction.get("id") or ""), str(lead["id"]))
        return out

    # ── the pass ─────────────────────────────────────────────────────────────

    def sweep(self, *, limit: int = MAX_PER_PASS, ask_for_contact: bool = True,
              company_name: str = "") -> dict:
        """One pass over unlinked interactions. Never raises - it runs behind the sweep.

        Two things happen per row and they are not alternatives: a comment that already
        carries an email becomes a lead, and one that does not gets a single DM asking
        for one. The second is what stops the interested-but-unreachable pile from being
        a graveyard - without it, the most interested person on the post is the one we
        never speak to.
        """
        created: list[dict] = []
        updated: list[dict] = []
        signals: list[dict] = []
        failed: list[dict] = []
        asked: list[dict] = []
        for row in self._unlinked(min(int(limit or MAX_PER_PASS), MAX_PER_PASS)):
            try:
                res = self.link_one(row)
            except Exception as e:
                log.warning(f"social lead link failed on {row.get('id')}: {e}")
                continue
            bucket = {"created": created, "updated": updated,
                      "signal": signals, "failed": failed}.get(res["outcome"])
            if bucket is not None:
                bucket.append(res)
            # Only the unreachable ones, and only while there is room under the cap.
            if (ask_for_contact and res["outcome"] == "signal"
                    and len(asked) < MAX_CONTACT_DMS_PER_PASS):
                try:
                    ask = self.ask_for_contact(row, company_name=company_name)
                    if ask.get("asked"):
                        asked.append(ask)
                except Exception as e:
                    log.warning(f"contact request failed on {row.get('id')}: {e}")
        if created or updated or asked:
            log.info(f"social leads: {len(created)} created, {len(updated)} updated, "
                     f"{len(asked)} asked for contact, "
                     f"{len(signals)} interested but unreachable")
        return {"created": created, "updated": updated, "signals": signals,
                "asked": asked, "failed": failed}
