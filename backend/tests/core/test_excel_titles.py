"""API-012: exported sheet titles are legal and unique."""

from app.core.excel_titles import safe_sheet_name


def test_illegal_characters_replaced():
    assert safe_sheet_name("CSE:II-A") == "CSE-II-A"
    assert not any(c in safe_sheet_name("A/B\\C?D*E[F]") for c in r':\/?*[]')


def test_duplicate_titles_are_disambiguated():
    used: set[str] = set()
    assert safe_sheet_name("CSE-A", used) == "CSE-A"
    assert safe_sheet_name("cse-a", used) == "cse-a (2)"
    assert safe_sheet_name("CSE-A", used) == "CSE-A (3)"
    assert len(used) == 3


def test_titles_are_capped_at_31_chars():
    assert len(safe_sheet_name("x" * 60)) <= 31
