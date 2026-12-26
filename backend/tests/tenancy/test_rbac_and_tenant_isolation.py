"""RBAC scope matrix and cross-tenant isolation (dev/test fixtures only).

No real persona credentials are required: the matrix is asserted against
``ScopeBuilder`` and the tenancy boundary is asserted against ORM rows created
for two synthetic tenants.
"""

from datetime import date

import pytest
from sqlalchemy import select

from app.core.authorization import AuthContext, ScopeBuilder
from app.core.tenancy.context import tenant_scope
from app.core.tenancy.repository import scope_select
from app.models import Admission, StoreDocument, StudentExpenseAccount, Voucher


def _ctx(role: str, tenant: str, **overrides) -> AuthContext:
    data = dict(
        uid=f"uid-{role}",
        user_id=f"u-{role}",
        email=f"{role}@qa.local",
        name=role,
        role=role,
        institution_id=tenant,
        department_id="dept-a",
        assigned_class_ids=["section-a"],
        auth_status="active",
    )
    data.update(overrides)
    return AuthContext(**data)


EXPECTED_SCOPES = {
    "super_admin": {"scope_class": None, "institution_id": None, "department_id": None, "student_id": None},
    "admin": {"scope_class": None, "institution_id": "tenant-a", "department_id": None, "student_id": None},
    "principal": {"scope_class": None, "institution_id": "tenant-a", "department_id": None, "student_id": None},
    "hod": {"scope_class": None, "institution_id": "tenant-a", "department_id": "dept-a", "student_id": None},
    "faculty": {"scope_class": None, "institution_id": "tenant-a", "department_id": "dept-a", "student_id": None},
    "student": {"scope_class": None, "institution_id": "tenant-a", "department_id": "dept-a", "student_id": "u-student"},
    "board": {"scope_class": None, "institution_id": "tenant-a", "department_id": None, "student_id": None},
    "store_keeper": {"scope_class": "campus", "institution_id": "tenant-a", "department_id": None, "student_id": None},
    "warden": {"scope_class": "campus", "institution_id": "tenant-a", "department_id": None, "student_id": None},
    "accounts_admin": {"scope_class": "campus", "institution_id": "tenant-a", "department_id": None, "student_id": None},
    "student_expenses_admin": {"scope_class": "campus", "institution_id": "tenant-a", "department_id": None, "student_id": None},
}


@pytest.mark.parametrize("role,expected", EXPECTED_SCOPES.items())
def test_scope_builder_matrix(role: str, expected: dict):
    ctx = _ctx(role, "tenant-a", scope_class=expected["scope_class"])
    scope = ScopeBuilder.for_user(ctx)
    assert scope.institution_id == expected["institution_id"]
    assert scope.department_id == expected["department_id"]
    assert scope.student_id == expected["student_id"]


@pytest.mark.asyncio
async def test_tenant_a_cannot_read_tenant_b_rows(two_tenants, db_session):
    tenant_a, tenant_b = two_tenants
    rows = [
        Voucher(
            id="v-b-rbac",
            institution_id=tenant_b.institution_id,
            voucher_no="TENANTB-V-RBAC",
            voucher_date=date.today(),
            voucher_type="PAYMENT",
            total_debit=1,
            total_credit=1,
            status="POSTED",
        ),
        StoreDocument(
            id="sd-b-rbac",
            institution_id=tenant_b.institution_id,
            document_type="PURCHASE",
            document_no="TENANTB-S-RBAC",
            document_date=date.today(),
            status="POSTED",
        ),
        Admission(
            id="adm-b-rbac",
            institution_id=tenant_b.institution_id,
            application_no="TENANTB-A-RBAC",
            student_name="Tenant B Student",
            state="draft",
        ),
        StudentExpenseAccount(
            id="sea-b-rbac",
            institution_id=tenant_b.institution_id,
            student_id="tenant-b-student-rbac",
            student_name="Tenant B Student",
            balance=0,
        ),
    ]
    db_session.add_all(rows)
    await db_session.flush()

    with tenant_scope(tenant_a.institution_id, role="admin"):
        for model, row_id in [
            (Voucher, "v-b-rbac"),
            (StoreDocument, "sd-b-rbac"),
            (Admission, "adm-b-rbac"),
            (StudentExpenseAccount, "sea-b-rbac"),
        ]:
            stmt = scope_select(select(model).where(model.id == row_id), model)
            assert (await db_session.execute(stmt)).scalar_one_or_none() is None

    with tenant_scope(tenant_b.institution_id, role="admin"):
        assert (
            await db_session.execute(
                scope_select(select(Voucher).where(Voucher.id == "v-b-rbac"), Voucher)
            )
        ).scalar_one_or_none() is not None
