"""DATABASE-006: fee catalogue has scoped DB uniqueness."""

from app.models.fee import FeeFirm, FeeHead, FeeStructure, FeeStructureLine


def _cols(model):
    return {
        tuple(c.name for c in con.columns)
        for con in model.__table_args__
        if hasattr(con, "columns")
    }


def test_fee_catalogue_uniques_are_scoped():
    assert ("institution_id", "code") in _cols(FeeFirm)
    assert ("institution_id", "code") in _cols(FeeHead)
    assert ("institution_id", "code", "version") in _cols(FeeStructure)
    assert ("structure_id", "head_id") in _cols(FeeStructureLine)
