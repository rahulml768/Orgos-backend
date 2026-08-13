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

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

SUBJECT_KIND = "inbound_reply_address"

_ADDR_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def addresses_in(text: str) -> list[str]:
    """Every address in a founder's reply, lowercased, in order.

    They answer in prose - "use info@zavorik.com for that one" - so this reads the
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

        # Nothing to reply to, or nowhere to reply from. Both are 'n/a' rather than a
        # question: an fyi nobody is answering needs no address, and an email that was
        # never a forward has no customer mailbox to match.
        if not wanted or row.get("kind") != "request":
            return self._save(email_id, {"identity_status": "n/a"})

        account = self._account_for(company_id, wanted)
        if account:
            return self._save(email_id, {
                "reply_from": wanted,
                "reply_account_ref": account.get("account_ref") or "",
                "identity_status": "resolved",
            })

        self._ask(row, wanted)
        return self._save(email_id, {"identity_status": "ask"})

    def record_from_answer(self, company_id: str, answer: str,
                           email_id: str | None = None) -> dict:
        """The founder named an address. Keep it, and unblock what was waiting.

        Kept on the account rather than on the email, because the next customer who writes
        to info@ must not produce the same question again. One answer, permanently.
        """
        addresses = addresses_in(answer)
        if not addresses:
            # They replied without naming an address ("the first one"). Recording nothing
            # is better than picking one - and the question stays open, so they are asked
            # again rather than a guess being sent to a customer.
            log.info("reply identity: answer named no address - leaving the question open")
            return {"recorded": False, "reason": "no address in the answer"}

        chosen = addresses[0]
        added = self._remember(company_id, chosen)
        out = {"recorded": bool(added), "address": chosen}

        if email_id:
            try:
                rows = (supabase.table("inbound_emails").select("*")
                        .eq("id", email_id).limit(1).execute().data or [])
                if rows:
                    out["email"] = self.resolve(rows[0])
            except Exception as e:
                log.warning(f"reply identity: could not re-resolve {email_id}: {e}")
        log.info(f"reply identity: {chosen} recorded for {company_id}")
        return out

    def known_addresses(self, company_id: str) -> list[str]:
        """Every address a connected account already claims - what the question offers.

        Naming the real options turns the question from something the founder has to
        compose into something they pick, and a question that is easy to answer is a
        question that gets answered.
        """
        out: list[str] = []
        try:
            from app.repositories.integration_repository import IntegrationRepository

            for acc in IntegrationRepository().get_accounts(company_id, self.PROVIDER):
                for a in (acc.get("config") or {}).get("addresses") or []:
                    a = str(a).strip().lower()
                    if a and a not in out:
                        out.append(a)
        except Exception as e:
            log.warning(f"reply identity: could not list known addresses: {e}")
        return out

    def sweep(self, limit: int = 25) -> dict:
        try:
            rows = (supabase.table("inbound_emails").select("*")
                    .is_("identity_status", "null").not_.is_("extracted_from", "null")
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
                subject_kind=SUBJECT_KIND, subject_id=str(row.get("id")),
                subject_label=(row.get("subject") or "a customer email")[:300],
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
