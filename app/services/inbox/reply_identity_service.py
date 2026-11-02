"""Which of the founder's addresses this reply must come from.

A customer wrote to info@. If the reply arrives from rahul@, their thread breaks and it
reads as a stranger answering a conversation they were never part of. So before anything is
drafted, this settles: which connected account can act as that address.

WHAT WE KNOW, AND HOW WE KNOW IT. `integrations.config.addresses` is the list of addresses
an account can send as. Nothing fills it automatically today: the Gmail send-as list is not
mapped as a capability, and `actions.py` is explicit that a vendor slug must be verified
against the live catalogue rather than guessed. So the list is built the honest way - the
founder is asked once per address, and the answer is kept.

That is not purely a fallback. Gmail can say an alias is VERIFIED; only the founder can say
which address they actually want customers to see. When the send-as list does get mapped it
fills the same field, and nothing here changes.

WHAT THIS STORES IS A CLAIM, NOT A PROOF. If the founder says they can send as info@ and
Gmail disagrees, the send fails - loudly, at send time, with an error. That is the right
way round: a loud failure is recoverable, while quietly replying from the wrong address is
not, because it looks like it worked.
"""

from __future__ import annotations

import re
import uuid

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

SUBJECT_KIND = "inbound_reply_address"

#: What to ask when the reply carried no address. Written as the follow-up it is - they
#: already said yes to something, and being asked the identical question again reads as not
#: having been listened to. It asks for the one thing that was missing and shows the shape,
#: because "which address" and "yes" is how this goes wrong.
REASK = (
    "Sorry - I need the address itself, not just a yes: I have to put it on the reply and "
    "I can't guess it. Write it out for me, like info@yourcompany.com."
)

#: Namespace for turning an address into the question's subject id.
_ADDRESS_NS = uuid.UUID("6f9c1f2e-6c3a-4f4b-9a1e-8b2d5c7e4a10")


def question_subject_id(address: str) -> str:
    """The question's identity, derived from the ADDRESS it is about.

    Measured on the first real run: two customer emails arrived for the same unknown
    address and the founder was asked the same question twice, word for word. The question
    had been keyed on the email, but it is not about the email - it is about the address,
    and the answer is the same for every message that ever comes to it. Three emails would
    have been three questions.

    Derived rather than stored because `open_questions.subject_id` is a uuid column, and
    the unique index on (company_id, subject_kind, subject_id) is what makes the second ask
    impossible - in the database, rather than in a check two concurrent sweeps can both
    pass. The address itself is carried in subject_label so the row is still readable.
    """
    return str(uuid.uuid5(_ADDRESS_NS, (address or "").strip().lower()))

_ADDR_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def addresses_in(text: str) -> list[str]:
    """Every address in a founder's reply, lowercased, in order.

    They answer in prose - "use agentra69@gmail.com for that one" - so this reads the
    addresses out rather than expecting a bare value.
    """
    seen, out = set(), []
    for m in _ADDR_RE.finditer(text or ""):
        a = m.group(0).lower()
        if a not in seen:
            seen.add(a)
            out.append(a)
    return out


class ReplyIdentityService:

    PROVIDER = "gmail"

    def resolve(self, row: dict) -> dict:
        """Settle where this reply comes from, or ask.

        Writes `identity_status` in every case, so "not looked at" stays distinguishable
        from "looked at and there is nothing to do".
        """
        email_id = row.get("id")
        company_id = row.get("company_id")
        wanted = (row.get("original_to") or "").strip().lower()

        # Mailbox mail is asked about only once MailClassifier has said a person wrote it
        # directly. Asking "which address should I reply from?" about a GitHub or job-site
        # notification is a question with no right answer. Left unresolved (not saved)
        # until the verdict exists; the classifier settles the rest itself.
        if (row.get("source") or "") == "inbox" and "mail_category" in row:
            if row.get("mail_category") is None:
                return {"identity_status": None, "waiting": "not classified yet"}
            if row.get("mail_category") != "person_waiting":
                return self._save(email_id, {"identity_status": "n/a"})

        # Nothing to reply to, or nowhere to reply from. Both are 'n/a' rather than a
        # question: an fyi nobody is answering needs no address, and an email that was
        # never a forward has no customer mailbox to match.
        if not wanted or row.get("kind") != "request":
            fields = {"identity_status": "n/a"}
            # And CLOSE the draft, rather than leaving draft_status null.
            #
            # The drafting sweep takes identity_status = 'resolved', so an 'n/a' row is
            # never offered to it and never writes anything - which left draft_status null
            # forever. Null there means "not looked at yet", so a forwarded email that
            # reached kind = request and then quietly died read as still in flight, on a
            # queue nothing was serving. That is the one failure this pipeline is built to
            # not have: no error, no approval, and nobody told.
            #
            # 'skipped' is what migration 096 already defines for exactly this, so this is
            # writing the state the design named rather than adding one.
            #
            # Only once kind is known. An untriaged row has kind null and would land here
            # via the `!= "request"` arm - marking that skipped would kill an email before
            # anyone had read it. The sweeps order this correctly (extract requires kind,
            # identity requires extracted_from); this guards the direct callers.
            if row.get("kind") and not row.get("draft_status"):
                fields["draft_status"] = "skipped"
                fields["draft_error"] = (
                    "no customer address to reply to" if row.get("kind") == "request"
                    else f"nothing is being asked ({row.get('kind')})")
            return self._save(email_id, fields)

        account = self._account_for(company_id, wanted)
        if not account:
            # Ask Gmail before asking the founder. The list is on their settings page and
            # we can read it, so a question here would be the product making a person do
            # its work - and the answer would be the same one Gmail already holds.
            #
            # Only on a miss, not on every resolve: this is a network call, and the
            # addresses it returns are already on file for every message after the first.
            if self.refresh_addresses(company_id):
                account = self._account_for(company_id, wanted)

        if account:
            return self._save(email_id, {
                "reply_from": wanted,
                "reply_account_ref": account.get("account_ref") or "",
                "identity_status": "resolved",
            })

        # Gmail was asked and does not have it either. NOW the founder is the only one who
        # knows - it is a shared mailbox, a forwarder, or an alias they have not verified.
        self._ask(row, wanted)
        return self._save(email_id, {"identity_status": "ask"})

    def record_from_answer(self, company_id: str, answer: str,
                           _unused: str | None = None) -> dict:
        """The founder named an address. Keep it, and unblock what was waiting.

        Kept on the account rather than on the email, because the next customer who writes
        to info@ must not produce the same question again. One answer, permanently.
        """
        addresses = addresses_in(answer)
        if not addresses:
            # They replied without naming an address - "yes", "haan", "the first one".
            # Recording nothing is right: a guessed address is a reply sent from somewhere
            # the customer never wrote to. But it is NOT enough on its own, because the
            # question was already closed before this ran, and a closed question about an
            # address can never be asked again - the unique index holds its key forever. So
            # this asks for it back, and says what was missing. Re-asking the original
            # sentence would get "yes" a second time.
            log.info("reply identity: answer named no address - asking again")
            return {"recorded": False, "reason": "no address in the answer",
                    "reask": REASK}

        chosen = addresses[0]
        added = self._remember(company_id, chosen)
        out = {"recorded": bool(added), "address": chosen}

        # Everything that was waiting, not just the email that happened to trigger the
        # question. The question is about an address, so the answer unblocks every message
        # ever sent to it - and anything still unresolved simply stays 'ask'.
        out["unblocked"] = self._reresolve_waiting(company_id)
        log.info(f"reply identity: {chosen} recorded for {company_id}, "
                 f"{out['unblocked']} email(s) unblocked")
        return out

    def _reresolve_waiting(self, company_id: str) -> int:
        try:
            from app.services.inbox.inbound_triage_service import admissible

            rows = (admissible(supabase.table("inbound_emails").select("*")
                               .eq("company_id", company_id)
                               .eq("identity_status", "ask"))
                    .execute().data or [])
        except Exception as e:
            log.warning(f"reply identity: could not list waiting emails: {e}")
            return 0
        freed = 0
        for row in rows:
            try:
                if self.resolve(row).get("identity_status") == "resolved":
                    freed += 1
            except Exception as e:
                log.warning(f"reply identity: re-resolve failed for {row.get('id')}: {e}")
        return freed

    def known_addresses(self, company_id: str, *, connected_only: bool = True) -> list[str]:
        """Addresses this company can send FROM - what the question offers.

        Naming the real options turns the question from something the founder has to
        compose into something they pick, and a question that is easy to answer is a
        question that gets answered.

        CONNECTED ONLY, which is what this always claimed to be and was not: the repository
        returns every row for the provider, disconnected ones included, so a mailbox the
        founder had revoked was still offered as a place to send from - and the send fails
        at the very end, after an approval, with a customer waiting.

        `connected_only=False` answers the OTHER question - "is this address one of ours at
        all" - which is a different thing and has to stay true after a disconnection. An
        address does not stop being the founder's because a token was revoked, and treating
        it as a stranger's would put them in their own graph as an outsider.
        """
        out: list[str] = []
        try:
            from app.repositories.integration_repository import IntegrationRepository

            for acc in IntegrationRepository().get_accounts(company_id, self.PROVIDER):
                if connected_only and (acc.get("status") or "").lower() != "connected":
                    continue
                for a in (acc.get("config") or {}).get("addresses") or []:
                    a = str(a).strip().lower()
                    if a and a not in out:
                        out.append(a)
        except Exception as e:
            log.warning(f"reply identity: could not list known addresses: {e}")
        return out

    def sweep(self, limit: int = 25) -> dict:
        try:
            from app.services.inbox.inbound_triage_service import admissible

            rows = (admissible(supabase.table("inbound_emails").select("*")
                               .is_("identity_status", "null")
                               .not_.is_("extracted_from", "null"))
                    .order("received_at").limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"reply identity sweep: could not list: {e}")
            return {"resolved": 0, "asked": 0}

        resolved = asked = 0
        for row in rows:
            try:
                out = self.resolve(row)
            except Exception as e:
                log.warning(f"reply identity sweep: {row.get('id')} raised: {e}")
                continue
            if out.get("identity_status") == "resolved":
                resolved += 1
            elif out.get("identity_status") == "ask":
                asked += 1
        if resolved or asked:
            log.info(f"reply identity sweep: {resolved} resolved, {asked} waiting on the founder")
        return {"resolved": resolved, "asked": asked}

    # ── internals ──────────────────────────────────────────────────────────────

    def refresh_addresses(self, company_id: str, *,
                          account_ref: str | None = None) -> list[str]:
        """Ask Gmail which addresses this account can actually send as.

        This is the answer the founder used to be asked for. Gmail has always known it -
        "Send mail as" is a settings page - and until `email.list_send_as` was mapped there
        was no way to reach it, so the honest fallback was a question. A question that can
        be answered by the product is a question that should not be asked.

        ONLY WHAT GMAIL WILL ACTUALLY ACCEPT. The primary address, and aliases Gmail
        reports as verified. An unverified alias is one Gmail refuses at send time, and
        recording it here would turn a question the founder could have answered into a
        failure they discover after approving a reply.

        Returns what was recorded. An empty list is a normal answer - a workspace on a
        backend with no such capability, or a call that failed - and the caller falls back
        to asking, which is where this started.
        """
        found = self._send_as_from_gmail(company_id, account_ref=account_ref)
        if not found:
            return []

        addresses = [a for a, _ in found]
        primary = next((a for a, is_primary in found if is_primary), "")
        try:
            from app.repositories.integration_repository import IntegrationRepository

            repo = IntegrationRepository()
            existing = ((repo.get_account(company_id, self.PROVIDER, account_ref)
                         if account_ref is not None
                         else repo.get_by_company_and_provider(company_id, self.PROVIDER))
                        or {})
            known = list((existing.get("config") or {}).get("addresses") or [])
            # Merged, not replaced. An address the founder named by hand is a fact Gmail's
            # list does not carry - a shared mailbox they forward from, say - and dropping
            # it would re-ask a question they already answered.
            merged = known + [a for a in addresses if a not in known]
            patch: dict = {"addresses": merged}
            if primary:
                # Kept because the SEND has to know it: replying inside a thread cannot set
                # a From address, so it is only safe when the address wanted IS the primary.
                patch["primary_address"] = primary
            repo.merge_config(company_id, self.PROVIDER, patch, account_ref=account_ref)
        except Exception as e:
            log.warning(f"reply identity: could not record the send-as list: {e}")
            return []

        log.info(f"reply identity: gmail can send as {addresses} (primary {primary or '?'})")
        return addresses

    @staticmethod
    def _send_as_from_gmail(company_id: str, *,
                            account_ref: str | None = None) -> list[tuple[str, bool]]:
        """[(address, is_primary)] straight from Gmail, or [] if it could not be asked."""
        from app.core.async_bridge import run_async_safe
        from app.services.integrations.integration_action_service import IntegrationActionService

        # run_async_safe rather than asyncio.run: this is reachable from an async request
        # handler (the accounts screen reconciling on load), where asyncio.run raises
        # outright - and a raise here reads as "this account has no send-as addresses",
        # which is how a working mailbox ends up unable to answer its own customers.
        result = run_async_safe(
            IntegrationActionService().execute(
                company_id, "gmail", "email.list_send_as", {},
                account_ref=account_ref or None),
            default={}, label="send-as list") or {}
        if not result.get("success"):
            log.info(f"reply identity: send-as unavailable - {result.get('error')}")
            return []

        data = result.get("data")
        rows = (data or {}).get("sendAs") if isinstance(data, dict) else None
        out: list[tuple[str, bool]] = []
        for row in rows or []:
            address = str((row or {}).get("sendAsEmail") or "").strip().lower()
            if not address:
                continue
            is_primary = bool(row.get("isPrimary"))
            # Gmail reports 'accepted' for a verified alias and 'pending' for one still
            # waiting on the confirmation mail. The primary carries no status because it
            # needs none. Anything else would fail at send.
            status = str(row.get("verificationStatus") or "").strip().lower()
            if is_primary or status in ("", "accepted"):
                out.append((address, is_primary))
        return out

    def _account_for(self, company_id: str, address: str):
        try:
            from app.repositories.integration_repository import IntegrationRepository

            return IntegrationRepository().find_by_address(
                company_id, self.PROVIDER, address)
        except Exception as e:
            # A lookup that could not run is not a match. Sending from a guessed address
            # is the one outcome this whole file exists to prevent.
            log.warning(f"reply identity: account lookup failed: {e}")
            return None

    def _remember(self, company_id: str, address: str) -> bool:
        """Add the address to the account that will send as it."""
        try:
            from app.repositories.integration_repository import IntegrationRepository

            repo = IntegrationRepository()
            existing = repo.get_by_company_and_provider(company_id, self.PROVIDER)
            known = list((existing or {}).get("config", {}).get("addresses") or [])
            if address in known:
                return True
            known.append(address)
            return bool(repo.merge_config(company_id, self.PROVIDER, {"addresses": known}))
        except Exception as e:
            log.warning(f"reply identity: could not remember {address}: {e}")
            return False

    def _ask(self, row: dict, wanted: str) -> None:
        known = self.known_addresses(row.get("company_id"))
        if known:
            options = " or ".join(known)
            question = (
                f"A customer wrote to {wanted} and I need to reply from an address you "
                f"can actually send as. I have {options} on file. Should I reply from "
                f"{wanted}, or one of those?"
            )
        else:
            question = (
                f"A customer wrote to {wanted}. Can you send from that address - is it "
                f"your Gmail or a send-as alias on it? If not, tell me which address to "
                f"reply from instead. Replying from the wrong one breaks their thread."
            )
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository

            OpenQuestionRepository().ask(
                row["company_id"], question,
                subject_kind=SUBJECT_KIND, subject_id=question_subject_id(wanted),
                subject_label=wanted[:300],
            )
        except Exception as e:
            log.warning(f"reply identity: could not record the question: {e}")

    @staticmethod
    def _save(email_id, fields: dict) -> dict:
        try:
            supabase.table("inbound_emails").update(fields).eq("id", email_id).execute()
        except Exception as e:
            log.warning(f"reply identity: could not save for {email_id}: {e}")
        return fields
