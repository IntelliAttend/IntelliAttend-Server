"""P2 regression tests: collect agreement ownership and generic-workflow guard."""

import pytest

from app.services.fee_service import FeeService, FeeStateError

TENANT_ID = "tenant_a"


@pytest.mark.asyncio
async def test_collect_rejects_agreement_of_another_student(session):
    from app.models.fee import FeeAgreement

    session.add_all(
        [
            FeeAgreement(
                id="agr-a",
                institution_id=TENANT_ID,
                student_id="student-a@test.edu",
                academic_year="2026-27",
                status="active",
                agreed_total=1000.0,
            ),
            FeeAgreement(
                id="agr-b",
                institution_id=TENANT_ID,
                student_id="student-b@test.edu",
                academic_year="2027-28",
                status="active",
                agreed_total=2000.0,
            ),
        ]
    )
    await session.commit()

    with pytest.raises(FeeStateError, match="does not belong"):
        await FeeService.collect(
            student_id="student-a@test.edu",
            amount=100.0,
            mode="cash",
            agreement_id="agr-b",
            academic_year="2026-27",
            session=session,
        )


def test_generic_workflow_router_has_no_impersonation_guard():
    import main
    from app.api.v1 import workflow as workflow_api

    for route in main.app.routes:
        if (
            type(route).__name__ == "_IncludedRouter"
            and getattr(route.include_context, "included_router", None)
            is workflow_api.router
        ):
            dependencies = route.include_context.dependencies or []
            assert any(
                getattr(getattr(dep, "dependency", None), "__qualname__", "").startswith(
                    "gated_no_impersonation"
                )
                for dep in dependencies
            ), "generic workflow router must block mutations during impersonation"
            return

    pytest.fail("workflow router is not included in the app")
