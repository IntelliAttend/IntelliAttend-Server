"""Accounts event subscribers.

Fee receipts stay where they are — in the Fees module. This subscriber is the
one bridge that mirrors every paid receipt into the central Accounts ledger,
so the Accounts dashboard and financial reports include fee income without
touching the Fees UI or tables.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.outbox import Outbox
from app.models.domain_event import DomainEventRecord
from app.modules.accounts.service import AccountsService

logger = logging.getLogger(__name__)


async def post_fee_receipt(session: AsyncSession, event: DomainEventRecord) -> None:
    """Mirror a paid fee receipt into the Accounts ledger (idempotently)."""
    tenant_id = event.institution_id
    if not tenant_id:
        logger.debug("fee.paid event %s has no tenant; skipping ledger post", event.id)
        return
    result = await AccountsService.post_fee_receipt(
        session, tenant_id, "system", event.payload or {}
    )
    if result and not result.get("duplicate"):
        logger.info(
            "fee receipt posted to accounts ledger: %s (%s)",
            result["voucher_no"], result["status"],
        )


def register() -> None:
    """Attach Accounts handlers to the Outbox. Called explicitly at startup."""
    Outbox.register("fee.paid")(post_fee_receipt)
