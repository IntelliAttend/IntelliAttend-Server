"""Runtime secret resolution from vault references.

Only opaque references are persisted. Concrete secrets are resolved at use
time by implementations of ``SecretResolver``; local development uses
environment variables, while production adapters can implement the same
interface for GCP/AWS/Vault without a schema change.
"""

from __future__ import annotations

import os
from typing import Protocol, runtime_checkable

from app.services.onboarding.gate_validator import RawSecretRejectedError, assert_no_raw_secret


@runtime_checkable
class SecretResolver(Protocol):
    def resolve(self, ref: str) -> str:
        """Resolve an allowlisted vault reference to a runtime secret."""


class LocalEnvSecretResolver:
    """Resolve ``env://NAME`` references from process environment variables."""

    prefix = "env://"

    def resolve(self, ref: str) -> str:
        assert_no_raw_secret(ref)
        if not ref.startswith(self.prefix):
            raise ValueError("Only env:// references are supported locally")
        name = ref[len(self.prefix):]
        if not name or any(ch.isspace() for ch in name):
            raise ValueError("Invalid environment reference")
        value = os.environ.get(name)
        if value is None or value == "":
            raise ValueError(f"Secret {name!r} is not configured")
        return value


class ChainedSecretResolver:
    """Dispatch by prefix; unrecognised providers fail closed."""

    def __init__(self, resolvers: dict[str, SecretResolver]) -> None:
        self._resolvers = dict(resolvers)

    def resolve(self, ref: str) -> str:
        assert_no_raw_secret(ref)
        scheme = ref.split("://", 1)[0] + "://"
        resolver = self._resolvers.get(scheme)
        if resolver is None:
            raise RawSecretRejectedError()
        return resolver.resolve(ref)
