"""
RBAC - company role permissions + department authority scoping.
"""

from __future__ import annotations

from app.repositories.company_repository import CompanyMemberRepository
from app.repositories.department_authority_repository import DepartmentAuthorityRepository
from app.repositories.permission_repository import PermissionRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_FULL_ACCESS_ROLES = frozenset({"owner", "admin"})


class RbacService:

    def __init__(self) -> None:
        self._members = CompanyMemberRepository()
        self._perms = PermissionRepository()
        self._authorities = DepartmentAuthorityRepository()

    def get_access_context(self, company_id: str, user_id: str) -> dict:
        membership = self._members.get_user_role(company_id, user_id)
        if not membership:
            return {
                "role": None,
                "permissions": [],
                "department_ids": [],
                "departments": [],
                "is_department_authority": False,
                "is_full_access": False,
            }

        role_row = membership.get("roles") or {}
        role_name = (role_row.get("name") or "member").lower()
        role_id = membership.get("role_id")
        permissions = self._perms.get_slugs_for_role(role_id) if role_id else []

        authorities: list[dict] = []
        try:
            authorities = self._authorities.get_active_for_user(company_id, user_id)
        except Exception as e:
            log.warning(f"department_authorities lookup failed: {e}")
        department_ids = [a["department_id"] for a in authorities if a.get("department_id")]
        is_head = any(a.get("authority_type") == "head" for a in authorities)
        is_full = role_name in _FULL_ACCESS_ROLES

        return {
            "role": role_name,
            "permissions": permissions,
            "department_ids": department_ids,
            "departments": [
                {
                    "id": a.get("department_id"),
                    "name": a.get("department_name"),
                    "authority_type": a.get("authority_type"),
                }
                for a in authorities
            ],
            "is_department_authority": bool(authorities) and is_head,
            "is_full_access": is_full,
        }

    def has_permission(self, ctx: dict, slug: str) -> bool:
        if ctx.get("is_full_access"):
            return True
        return slug in (ctx.get("permissions") or [])

    def can_access_department(self, ctx: dict, department_id: str | None) -> bool:
        if ctx.get("is_full_access"):
            return True
        if not department_id:
            return True
        return department_id in (ctx.get("department_ids") or [])

    def can_review_approval(self, ctx: dict, approval: dict, owner_id: str | None) -> bool:
        if ctx.get("is_full_access"):
            return True
        stage = (approval.get("approval_stage") or "ceo").lower()
        user_id = ctx.get("user_id")
        if stage == "department_authority":
            return (
                self.has_permission(ctx, "approvals.review_department")
                and approval.get("assigned_to_user_id") == user_id
            )
        if stage == "ceo":
            return self.has_permission(ctx, "approvals.review_ceo")
        return False

    def enrich_context(self, ctx: dict, user_id: str) -> dict:
        return {**ctx, "user_id": user_id}
