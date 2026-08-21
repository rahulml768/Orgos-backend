"""Human RBAC and invitation routing tests."""

from app.services.company.rbac_service import RbacService


def test_dept_authority_permissions_subset():
    svc = RbacService()
    ctx = {
        "role": "manager",
        "permissions": [
            "departments.view",
            "approvals.review_department",
            "chat.employees",
            "discussions.view",
        ],
        "department_ids": ["dept-1"],
        "is_department_authority": True,
        "is_full_access": False,
        "user_id": "user-1",
    }
    assert svc.has_permission(ctx, "chat.employees")
    assert not svc.has_permission(ctx, "chat.alex")
    assert svc.can_access_department(ctx, "dept-1")
    assert not svc.can_access_department(ctx, "dept-2")


def test_approval_review_department_stage():
    svc = RbacService()
    ctx = {
        "permissions": ["approvals.review_department"],
        "is_full_access": False,
        "user_id": "head-1",
    }
    approval = {
        "approval_stage": "department_authority",
        "assigned_to_user_id": "head-1",
        "status": "pending",
    }
    assert svc.can_review_approval(ctx, approval, "owner-1")
