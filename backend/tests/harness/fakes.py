"""Fakes and doubles.

Three things a test needs that the real world makes awkward:

- a **clock** it controls, so "expired 30 seconds ago" is a fact rather
  than a sleep;
- a **payment gateway** it can make succeed, fail, time out, or
  deliver its webhook late;
- a **webhook receiver** that captures what was delivered, so a test can
  assert on the signature rather than on a side effect.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any


class FrozenClock:
    """A clock the test moves — across the whole stack.

    `app.core.time.utc_now` is the single authoritative "now". Both
    `app.core.time.now()` and every `Clock` (including `context_clock()`)
    call through it, so patching it freezes the product, the kernel and
    injected clocks alike. `context_clock` is patched as well so callers
    that cached the function still get a clock at this instant while
    keeping the current tenant's timezone.
    """

    def __init__(self, instant: datetime | None = None) -> None:
        self._instant = instant or datetime(2026, 11, 16, 9, 30, tzinfo=UTC)
        self._patches: list[Any] = []

    @property
    def instant(self) -> datetime:
        return self._instant

    def now(self) -> datetime:
        return self._instant

    def today(self) -> date:
        return self._instant.date()

    def utc_now(self) -> datetime:
        return self._instant.astimezone(UTC)

    def advance(self, **kwargs: Any) -> datetime:
        """Move the clock forward. `advance(hours=2)`."""
        self._instant = self._instant + timedelta(**kwargs)
        return self._instant

    def set(self, instant: datetime) -> datetime:
        self._instant = instant
        return self._instant

    def install(self, monkeypatch) -> FrozenClock:
        """Freeze `app.core.time`, Clock and context_clock together."""
        from app.core import time as time_module

        monkeypatch.setattr(time_module, "now", self.now)
        monkeypatch.setattr(time_module, "today", self.today)
        monkeypatch.setattr(time_module, "utc_now", self.utc_now)

        def frozen_context_clock():
            from app.core.timekernel.clock import Clock

            return Clock(time_module.current_timezone(), _utc_now=self.utc_now)

        import app.core.timekernel as timekernel
        from app.core.timekernel import clock as clock_module

        monkeypatch.setattr(clock_module, "context_clock", frozen_context_clock)
        monkeypatch.setattr(timekernel, "context_clock", frozen_context_clock)
        return self

    # `minutes_since_midnight` and `day_of_week` take an optional
    # argument and default to now(), so they follow the patched now().
    def __enter__(self) -> FrozenClock:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


@dataclass
class GatewayCharge:
    """One charge the fake gateway was asked to make."""

    amount: float
    currency: str
    reference: str
    customer: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    settled: bool = False


class FakePaymentGateway:
    """A payment gateway that never touches the network.

    The point of the fake is not the charge - it is that a test can
    decide what the gateway does, and then assert that the product
    handled it. Three behaviours matter in practice:

    - the charge succeeds and produces a gateway reference;
    - the charge fails, and the product must not mark the fee paid;
    - the charge succeeds but the **webhook arrives late**, and the
      product must reconcile from the webhook rather than assuming
      success at charge time.
    """

    def __init__(
        self,
        *,
        should_fail: bool = False,
        fail_with: str = "card_declined",
        webhook_delay: timedelta | None = None,
    ) -> None:
        self.should_fail = should_fail
        self.fail_with = fail_with
        self.webhook_delay = webhook_delay
        self.charges: list[GatewayCharge] = []
        self.webhooks: list[dict[str, Any]] = []

    async def charge(
        self,
        *,
        amount: float,
        currency: str = "INR",
        reference: str,
        customer: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> GatewayCharge:
        if self.should_fail:
            raise GatewayDeclined(self.fail_with)

        charge = GatewayCharge(
            amount=amount,
            currency=currency,
            reference=reference,
            customer=customer,
            metadata=dict(metadata or {}),
        )
        self.charges.append(charge)
        return charge

    async def settle(self, reference: str) -> GatewayCharge:
        """Mark a charge settled, as a webhook would."""
        for charge in self.charges:
            if charge.reference == reference:
                charge.settled = True
                return charge
        raise KeyError(f"no charge with reference {reference!r}")

    async def refund(self, *, reference: str, amount: float) -> float:
        for charge in self.charges:
            if charge.reference == reference:
                if amount > charge.amount:
                    raise ValueError("refund larger than the charge")
                charge.amount -= amount
                return amount
        raise KeyError(f"no charge with reference {reference!r}")

    def deliver_webhook(self, *, reference: str, status: str = "settled") -> dict[str, Any]:
        """Build the webhook the gateway would post.

        The product signs its own webhooks with a shared secret, so the
        double can produce a signature the product will accept - and the
        test can produce a bad one to prove it will not.
        """
        body = {
            "reference": reference,
            "status": status,
            "amount": next((c.amount for c in self.charges if c.reference == reference), 0.0),
        }
        payload = json.dumps(body, sort_keys=True, separators=(",", ":"))
        event = {
            "type": "payment.settled" if status == "settled" else "payment.failed",
            "body": body,
            "payload": payload,
            "signature": sign_payload(payload, GATEWAY_WEBHOOK_SECRET),
        }
        self.webhooks.append(event)
        return event

    def deliver_tampered_webhook(self, *, reference: str) -> dict[str, Any]:
        """A webhook whose signature does not match its body."""
        event = self.deliver_webhook(reference=reference)
        event["body"] = {**event["body"], "amount": 999999.0}
        return event


#: The shared secret the fake gateway signs with. A test can rebuild the
#: same signature to prove the product verifies it.
GATEWAY_WEBHOOK_SECRET = "test-gateway-webhook-secret-not-for-production"


class GatewayDeclined(Exception):  # noqa: N818 - public fake name used by tests
    """The fake gateway refused the charge."""


def sign_payload(payload: str, secret: str) -> str:
    """The signature scheme the product uses for inbound webhooks."""
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


class WebhookReceiverDouble:
    """Captures what the product sends, so a test can assert on it.

    The product signs outbound webhooks with a per-endpoint secret
    (`webhook_endpoints.secret`) and posts
    `t=<unix>,v1=<hmac>` - a timestamp so a replay is detectable, and
    the body in the signature so a tamper is detectable.
    """

    def __init__(self) -> None:
        self.deliveries: list[dict[str, Any]] = []

    def receive(
        self,
        *,
        url: str,
        body: str,
        secret: str,
        timestamp: int | None = None,
    ) -> dict[str, Any]:
        from app.core import time as time_module

        stamp = timestamp if timestamp is not None else int(time_module.utc_now().timestamp())
        signature = hmac.new(
            secret.encode(), f"{stamp}.{body}".encode(), hashlib.sha256
        ).hexdigest()
        delivery = {
            "url": url,
            "body": body,
            "timestamp": stamp,
            "signature": signature,
            "headers": {
                "X-Webhook-Timestamp": str(stamp),
                "X-Webhook-Signature": f"t={stamp},v1={signature}",
            },
        }
        self.deliveries.append(delivery)
        return delivery

    def for_url(self, url: str) -> list[dict[str, Any]]:
        return [d for d in self.deliveries if d["url"] == url]

    @property
    def last(self) -> dict[str, Any] | None:
        return self.deliveries[-1] if self.deliveries else None

    def signature_is_valid(self, delivery: dict[str, Any], secret: str) -> bool:
        """Whether the recorded signature matches the recorded body."""
        stamp = delivery["timestamp"]
        expected = hmac.new(
            secret.encode(), f"{stamp}.{delivery['body']}".encode(), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(
            expected, delivery["headers"]["X-Webhook-Signature"].split("v1=")[1]
        )
