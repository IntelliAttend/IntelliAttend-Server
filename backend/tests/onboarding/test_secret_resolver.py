"""Secret resolver: vault refs only, raw secrets refused, no value echo."""

from __future__ import annotations

import pytest

from app.services.onboarding.gate_validator import RawSecretRejectedError
from app.services.onboarding.secret_resolver import ChainedSecretResolver, LocalEnvSecretResolver


def test_local_env_resolves_ref(monkeypatch):
    monkeypatch.setenv("ONBOARDING_TEST_SECRET", "resolved-value")
    assert LocalEnvSecretResolver().resolve("env://ONBOARDING_TEST_SECRET") == "resolved-value"


def test_missing_env_secret_fails():
    with pytest.raises(ValueError) as exc:
        LocalEnvSecretResolver().resolve("env://ONBOARDING_DOES_NOT_EXIST_XYZ")
    assert "ONBOARDING_DOES_NOT_EXIST_XYZ" in str(exc.value)


@pytest.mark.parametrize("raw", ["rzp_live_abc", "sk_live_abc", "SuperSecretPlaintext123!"])
def test_raw_secret_is_rejected_without_echo(raw):
    with pytest.raises(RawSecretRejectedError) as exc:
        LocalEnvSecretResolver().resolve(raw)
    assert raw not in str(exc.value)


def test_chained_resolver_dispatches_by_prefix(monkeypatch):
    monkeypatch.setenv("ONBOARDING_TEST_SECRET", "resolved-value")
    chained = ChainedSecretResolver({"env://": LocalEnvSecretResolver()})
    assert chained.resolve("env://ONBOARDING_TEST_SECRET") == "resolved-value"
    with pytest.raises(RawSecretRejectedError):
        chained.resolve("vault://secret/data/key")
