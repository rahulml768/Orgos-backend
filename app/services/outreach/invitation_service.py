from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta

_EMAIL_TIMEOUT = 12  # seconds before we give up and return the invite anyway

from app.repositories.invitation_repository import InvitationRepository
from app.repositories.department_authority_repository import DepartmentAuthorityRepository
from app.repositories.company_repository import CompanyMemberRepository, CompanyRepository
from app.repositories.role_repository import RoleRepository
from app.repositories.agent_repository import AgentRepository
from app.repositories.department_repository import DepartmentRepository
from app.repositories.user_repository import UserRepository, UserSessionRepository
from app.services.company.rbac_service import RbacService
from app.core.config import FRONTEND_URL
from app.core.email import send_invitation_email
from app.core.exceptions import AppException
from app.core.logger import get_logger

log = get_logger(__name__)


class InvitationService:

    def __init__(self) -> None:
        self._invites = InvitationRepository()
        self._authorities = DepartmentAuthorityRepository()
        self._members = CompanyMemberRepository()
        self._companies = CompanyRepository()
        self._roles = RoleRepository()
        self._users = UserRepository()
        self._sessions = UserSessionRepository()
        self._rbac = RbacService()
        self._agents = AgentRepository()
        self._departments = DepartmentRepository()

    def list_invitations(self, company_id: str) -> list[dict]:
        rows = self._invites.list_for_company(company_id)
        for r in rows:
            if (r.get("status") or "").lower() == "pending" and r.get("token"):
                r["invite_url"] = f"{FRONTEND_URL}/invite/{r['token']}"
        return rows

    def list_authorities(self, company_id: str) -> list[dict]:
        return self._authorities.list_for_company(company_id)

    def list_department_roles(self, company_id: str, department_id: str) -> list[dict]:
        """Roles a person could be invited into for this department.

        Read from the department's actual roster rather than a fixed list, so a
        department that was customised - or a whole new department - offers the roles
        it really has instead of a menu someone forgot to update. The caller can still
        send any other role as free text; this is a starting point, not a whitelist.
        """
        dept = self._departments.find_one(id=department_id) if self._departments else None
        if not dept or dept.get("company_id") != company_id:
            raise AppException(404, "DEPARTMENT_NOT_FOUND", "Department not found")

        seen: dict[str, dict] = {}
        for emp in (self._agents.get_by_department(department_id) or []):
            role = (emp.get("role") or "").strip().lower()
            if not role or role in seen:
                continue
            seen[role] = {
                "role": role,
                "label": role.replace("_", " ").title(),
                # Naming who currently covers it tells the inviter whether this human
                # is taking work over from an AI teammate or joining alongside one.
                "currently": emp.get("name"),
            }
        return sorted(seen.values(), key=lambda r: r["label"])

    def get_public_invite(self, token: str) -> dict:
        inv = self._invites.get_by_token(token)
        if not inv:
            raise AppException(404, "INVITE_NOT_FOUND", "Invitation not found")
        if (inv.get("status") or "").lower() != "pending":
            raise AppException(400, "INVITE_USED", "This invitation is no longer valid")
        expires = inv.get("expires_at")
        if expires:
            try:
                exp = datetime.fromisoformat(expires.replace("Z", "+00:00"))
                if exp < datetime.now(timezone.utc):
                    raise AppException(400, "INVITE_EXPIRED", "This invitation has expired")
            except AppException:
                raise
            except Exception:
                pass
        return {
            "email": inv.get("email"),
            "first_name": inv.get("first_name"),
            "last_name": inv.get("last_name"),
            "company_name": inv.get("company_name"),
            "department_name": inv.get("department_name"),
            "department_id": inv.get("department_id"),
            "role_name": inv.get("role_name"),
            "authority_type": inv.get("authority_type"),
            "department_role": inv.get("department_role"),
        }

    async def create_invitation(
        self,
        company_id: str,
        invited_by: str,
        *,
        email: str,
        department_id: str,
        first_name: str = "",
        last_name: str = "",
        authority_type: str = "head",
        department_role: str | None = None,
        role_name: str | None = None,
    ) -> dict:
        email = (email or "").strip().lower()
        if not email or not department_id:
            raise AppException(400, "INVALID_INVITE", "Email and department are required")
        department_role = (department_role or "").strip().lower() or None

        # Who they are in the org is a separate question from what they do in the
        # department: someone can write content without being able to approve spend.
        # Owner is never grantable by invitation - a company has one.
        wanted = (role_name or "").strip().lower() or "manager"
        if wanted == "owner":
            raise AppException(403, "ROLE_FORBIDDEN", "Ownership cannot be granted by invitation")
        assigned_role = self._roles.get_by_name(wanted)
        if not assigned_role:
            raise AppException(400, "ROLE_UNKNOWN", f"No such role: {wanted}")

        company = self._companies.find_one(id=company_id)
        if not company:
            raise AppException(404, "COMPANY_NOT_FOUND", "Company not found")

        inviter = self._users.get_by_user_id(invited_by) or {}
        inviter_name = inviter.get("first_name") or inviter.get("email", "A teammate")

        expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
        payload = {
            "company_id": company_id,
            "invited_by": invited_by,
            "email": email.strip().lower(),
            "role_id": assigned_role["id"],
            "department_id": department_id,
            "first_name": first_name.strip() or None,
            "last_name": last_name.strip() or None,
            "authority_type": authority_type,
            "department_role": department_role,
            "status": "pending",
            "expires_at": expires,
        }

        existing = self._invites.find_by_company_email(company_id, email)
        try:
            if existing:
                if (existing.get("status") or "").lower() == "accepted":
                    raise AppException(
                        409, "ALREADY_JOINED",
                        f"{email} already joined this workspace.",
                    )
                row = self._invites.update_invitation(existing["id"], payload)
                if not row:
                    raise AppException(500, "INVITE_FAILED", "Could not update invitation")
            else:
                row = self._invites.create(payload)
                if not row:
                    raise AppException(
                        500, "INVITE_FAILED",
                        "Could not create invitation - run migration 043 on Supabase if you have not yet.",
                    )
        except AppException:
            raise
        except Exception as e:
            err = str(e).lower()
            if "unique" in err or "duplicate" in err:
                existing = self._invites.find_by_company_email(company_id, email)
                if existing:
                    row = self._invites.update_invitation(existing["id"], payload)
                    if row:
                        pass
                    else:
                        raise AppException(500, "INVITE_FAILED", "Could not refresh invitation") from e
                else:
                    raise AppException(409, "INVITE_DUPLICATE", "Invitation already exists for this email.") from e
            elif "department_id" in err or "authority_type" in err or "column" in err:
                raise AppException(
                    500, "MIGRATION_REQUIRED",
                    "Database needs migration 043_human_rbac.sql - apply it in Supabase SQL editor.",
                ) from e
            log.error(f"create_invitation failed: {e}")
            raise AppException(500, "INVITE_FAILED", f"Could not save invitation: {str(e)[:180]}") from e

        dept_name = "your department"
        try:
            from app.db.client import supabase
            dept = (
                supabase.table("departments")
                .select("name")
                .eq("id", department_id)
                .maybe_single()
                .execute()
            )
            if dept and dept.data:
                dept_name = dept.data.get("name") or dept_name
        except Exception:
            pass

        role_label = (
            department_role.replace("_", " ").title() if department_role
            else "Department Manager"
        )
        invite_url = f"{FRONTEND_URL}/invite/{row['token']}"
        email_sent = False
        try:
            email_sent = await asyncio.wait_for(
                send_invitation_email(
                    to=email,
                    invited_by=inviter_name,
                    company_name=company.get("name") or "Agentra",
                    role=f"{role_label} - {dept_name}",
                    invite_url=invite_url,
                ),
                timeout=_EMAIL_TIMEOUT,
            )
        except asyncio.TimeoutError:
            log.warning(f"invite email timed out after {_EMAIL_TIMEOUT}s - invite saved, email skipped")
        except Exception as e:
            log.warning(f"invite email failed: {e}")

        from app.services.company import activity_log
        activity_log.record(
            company_id, "member_invited", actor_type="human", actor_id=invited_by, actor_name=inviter_name,
            entity_type="invitation", entity_id=row.get("id"), entity_title=email, department_id=department_id,
        )
        return {**row, "invite_url": invite_url, "email_sent": email_sent}

    def accept_invitation(
        self,
        token: str,
        *,
        user_id: str | None = None,
        email: str | None = None,
        password: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
    ) -> dict:
        inv = self._invites.get_by_token(token)
        if not inv:
            raise AppException(404, "INVITE_NOT_FOUND", "Invitation not found")
        if (inv.get("status") or "").lower() != "pending":
            raise AppException(400, "INVITE_USED", "Invitation already used")

        invite_email = (inv.get("email") or "").strip().lower()
        if email and email.strip().lower() != invite_email:
            raise AppException(400, "EMAIL_MISMATCH", "Email must match the invitation")

        profile = None
        if user_id:
            profile = self._users.get_by_user_id(user_id)
            if profile and (profile.get("email") or "").lower() != invite_email:
                raise AppException(400, "EMAIL_MISMATCH", "Signed-in email does not match invitation")
        elif password:
            existing = self._users.find_by_email(invite_email)
            if existing:
                raise AppException(409, "EMAIL_EXISTS", "Account exists - please log in to accept")
            profile = self._users.create_user(
                email=invite_email,
                password=password,
                first_name=first_name or inv.get("first_name") or "",
                last_name=last_name or inv.get("last_name") or "",
            )
            user_id = profile["id"]
        else:
            existing = self._users.find_by_email(invite_email)
            if not existing:
                raise AppException(400, "NEEDS_SIGNUP", "Create an account to accept this invitation")
            user_id = existing["id"]
            profile = existing

        company_id = inv["company_id"]
        existing_member = self._members.get_user_role(company_id, user_id)
        if not existing_member:
            self._members._db.table("company_members").insert({
                "company_id": company_id,
                "user_id": user_id,
                "role_id": inv["role_id"],
                "invited_by": inv.get("invited_by"),
            }).execute()

        dept_id = inv.get("department_id")
        if dept_id:
            existing_auth = self._authorities.get_active_for_user(company_id, user_id)
            if not any(a.get("department_id") == dept_id for a in existing_auth):
                self._authorities.create({
                    "company_id": company_id,
                    "department_id": dept_id,
                    "user_id": user_id,
                    "authority_type": inv.get("authority_type") or "head",
                    "department_role": inv.get("department_role"),
                    "invited_by": inv.get("invited_by"),
                    "is_active": True,
                })

        self._sessions._db.table("user_sessions").upsert(
            {"user_id": user_id, "active_company_id": company_id},
            on_conflict="user_id",
        ).execute()

        self._invites.mark_accepted(inv["id"])
        log.info(f"Invitation accepted: {invite_email} → company {company_id}")
        from app.services.company import activity_log
        activity_log.record(
            company_id, "member_joined", actor_type="human", actor_id=user_id, actor_name=invite_email,
            entity_type="invitation", entity_id=inv["id"], entity_title=invite_email,
            department_id=inv.get("department_id"),
        )

        from app.core.jwt_utils import create_access_token
        token_jwt = create_access_token(user_id=user_id, email=invite_email)
        access = self._rbac.get_access_context(company_id, user_id)
        return {
            "access_token": token_jwt,
            "user": {k: v for k, v in (profile or {}).items() if k != "password_hash"},
            "has_workspace": True,
            "company_id": company_id,
            "company_name": inv.get("company_name") or "Workspace",
            "access": access,
        }

    def cancel_invitation(self, company_id: str, invitation_id: str) -> bool:
        invite = self._invites.get_by_id(invitation_id, company_id) or {}
        done = self._invites.cancel(invitation_id, company_id)
        if done:
            from app.services.company import activity_log
            activity_log.record(
                company_id, "invitation_cancelled", actor_type="human", actor_name="A teammate",
                entity_type="invitation", entity_id=invitation_id, entity_title=invite.get("email"),
                department_id=invite.get("department_id"),
            )
        return done

    async def resend_invitation(self, company_id: str, invitation_id: str) -> dict:
        """Resend invite email. Blocked if the invite is still pending and not yet expired
        (i.e. the original email was sent within the last 7 days). Expired → always allowed."""
        inv = self._invites.get_by_id(invitation_id, company_id)
        if not inv:
            raise AppException(404, "INVITE_NOT_FOUND", "Invitation not found")
        if (inv.get("status") or "").lower() != "pending":
            raise AppException(400, "INVITE_USED", "Can only resend pending invitations")

        expires = inv.get("expires_at")
        is_expired = False
        if expires:
            try:
                exp = datetime.fromisoformat(expires.replace("Z", "+00:00"))
                is_expired = exp < datetime.now(timezone.utc)
            except Exception:
                pass
        if not is_expired:
            raise AppException(
                400, "INVITE_ALREADY_SENT",
                "Email already sent - wait until this invitation expires (7 days) before resending, or cancel and re-invite.",
            )

        new_expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
        self._invites.update_invitation(invitation_id, {"expires_at": new_expires, "status": "pending"})

        company = self._companies.find_one(id=company_id) or {}
        invite_url = f"{FRONTEND_URL}/invite/{inv['token']}"
        email_sent = False
        try:
            email_sent = await asyncio.wait_for(
                send_invitation_email(
                    to=inv["email"],
                    invited_by="Admin",
                    company_name=company.get("name") or "Agentra",
                    role="Department authority",
                    invite_url=invite_url,
                ),
                timeout=_EMAIL_TIMEOUT,
            )
        except asyncio.TimeoutError:
            log.warning(f"resend email timed out after {_EMAIL_TIMEOUT}s - invite refreshed, email skipped")
        except Exception as e:
            log.warning(f"resend invite email failed: {e}")

        return {"email_sent": email_sent, "invite_url": invite_url}
