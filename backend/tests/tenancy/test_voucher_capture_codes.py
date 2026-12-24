"""Unit checks on tenant-salted, single-use capture-code primitives."""
from app.modules.artifacts.router import _CAPTURE_ALPHABET, _capture_hash


def test_capture_hash_is_tenant_salted():
    assert _capture_hash("tenant_a", "ABCD2345") != _capture_hash("tenant_b", "ABCD2345")
    assert _capture_hash("tenant_a", "abcd2345") == _capture_hash("tenant_a", "ABCD2345")
    assert len(_capture_hash("tenant_a", "ABCD2345")) == 64


def test_capture_alphabet_avoids_ambiguous_characters():
    for ch in "0O1IL":
        assert ch not in _CAPTURE_ALPHABET
    assert len(set(_CAPTURE_ALPHABET)) == len(_CAPTURE_ALPHABET)
