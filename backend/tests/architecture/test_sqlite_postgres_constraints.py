"""SQLite and PostgreSQL must agree about the same row.

The unit suite runs on SQLite. Production runs on PostgreSQL. Where a
table's constraints are written twice - once in the model, once in the
migration - the two can drift, and the drift is invisible until a
production insert fails.

Both of these had drifted:

- `academic_terms.academic_year`. PostgreSQL wanted `^[0-9]{4}-[0-9]{2}$`
  ("2026-27", seven characters). The SQLite mirror wanted length 9 with
  dashes at positions 5 and 8 - so it REJECTED the intended value and
  accepted "2026-27-x". Because the unit suite never inserted into
  `academic_terms`, the academic-term code paths were untested.

- `institutions.slug`. PostgreSQL wanted `^[a-z][a-z0-9-]{2,31}$`. The
  SQLite mirror checked only "lowercase, 3..32 characters, starts with a
  letter" - so it PERMITTED "my_school" and "my school", which
  PostgreSQL rejects. A slug could pass every test and fail in
  production.

This test states the PostgreSQL rules as data and checks the SQLite
mirror against them, so the next drift fails here instead of in a
customer's database.

    python -m pytest tests/architecture/test_sqlite_postgres_constraints.py -v
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import Column, MetaData, String, Table, create_engine
from sqlalchemy.exc import IntegrityError

# The authoritative PostgreSQL rules, taken from the migrations.
# (table, column, constraint name, regex, source)
POSTGRES_RULES = [
    (
        "institutions",
        "slug",
        "ck_institutions_slug_format",
        r"^[a-z][a-z0-9-]{2,31}$",
        "migration 0043",
    ),
    (
        "academic_terms",
        "academic_year",
        "ck_academic_terms_academic_year",
        r"^[0-9]{4}-[0-9]{2}$",
        "migration 0048",
    ),
]

#: Values to try. The intended shape, the shapes just outside it, and the
#: shapes a human would actually type.
CANDIDATES = [
    "2026-27",
    "2026-2027",
    "2026-27-x",
    "20262-27",
    "202-27",
    "abcd-ef",
    "2026_27",
    "2026-27 ",
    " 2026-27",
    "2026-2",
    "2026-271",
    "",
    "school",
    "my-school",
    "my_school",
    "my school",
    "My-School",
    "a",
    "ab",
    "abc",
    "a" * 32,
    "a" * 33,
    "1-school",
    "-school",
    "school-",
    "scho ol",
    "school.1",
]


@pytest.fixture
def engine():
    e = create_engine("sqlite://")
    yield e
    e.dispose()


def _probe_table(engine, table: str, column: str, constraint_name: str):
    """A one-column table carrying the real table's CHECK constraints.

    The constraints are copied from the shipped model, so the test
    exercises the definition that actually runs - not a transcription of
    it.
    """
    from sqlalchemy import CheckConstraint

    from app.models.base import Base

    metadata = MetaData()
    probe = Table(
        f"probe_{table}",
        metadata,
        Column("id", String(40), primary_key=True),
        Column(column, String(40), nullable=False),
    )

    real = Base.metadata.tables[table]
    for constraint in real.constraints:
        if not constraint.name:
            continue
        # Only the constraint under test: the others reference columns this
        # probe table does not have.
        if not constraint.name.endswith(constraint_name):
            continue
        probe.append_constraint(
            CheckConstraint(
                constraint.sqltext, name=constraint.name
            ).ddl_if(dialect="sqlite")
        )
    probe.create(bind=engine)
    return probe


class TestTheSqliteMirrorMatchesPostgres:
    """For every value, SQLite must accept exactly what PostgreSQL accepts."""

    @pytest.mark.parametrize("table,column,constraint,pattern,source", POSTGRES_RULES)
    def test_the_mirror_exists_in_the_model(
        self, table, column, constraint, pattern, source
    ):
        from app.models.base import Base

        tbl = Base.metadata.tables[table]
        # SQLAlchemy namespaces a constraint name with its table name when it
        # creates the table, so the model says
        # "academic_terms_ck_academic_terms_academic_year" where the
        # migration says "ck_academic_terms_academic_year". Match on the
        # suffix: the NAME is a label, the BEHAVIOUR is the constraint.
        names = {c.name for c in tbl.constraints}
        assert any(n.endswith(constraint) for n in names), (
            f"{table}.{constraint} is missing from the model. "
            f"The PostgreSQL constraint comes from {source} and the SQLite "
            "mirror has to exist for the test suite to enforce it. "
            f"Found: {sorted(names)}"
        )

    @pytest.mark.parametrize("table,column,constraint,pattern,source", POSTGRES_RULES)
    def test_sqlite_agrees_with_postgres(
        self, engine, table, column, constraint, pattern, source
    ):
        """The whole point: the same values, accepted or rejected, on both.

        A value is accepted by SQLite if the insert does not raise, and by
        PostgreSQL if the regex matches. They must agree on every value
        tried.
        """
        probe = _probe_table(engine, table, column, constraint)
        regex = re.compile(pattern)

        for index, value in enumerate(CANDIDATES):
            sqlite_ok = self._sqlite_accepts(engine, probe, column, value, index)
            postgres_ok = bool(regex.match(value))
            assert sqlite_ok == postgres_ok, (
                f"{table}.{column} = {value!r}: SQLite says "
                f"{'accept' if sqlite_ok else 'reject'}, PostgreSQL says "
                f"{'accept' if postgres_ok else 'reject'}. The two must agree "
                f"(PostgreSQL rule from {source})."
            )

    def _sqlite_accepts(
        self, engine, probe, column: str, value: str, index: int
    ) -> bool:
        from sqlalchemy import delete

        try:
            with engine.begin() as conn:
                conn.execute(probe.insert().values(id=f"r{index}", **{column: value}))
        except IntegrityError:
            return False
        finally:
            with engine.begin() as conn:
                conn.execute(delete(probe))
        return True


class TestTheRealValuesWork:
    """The values the product actually uses must be insertable."""

    async def test_a_real_academic_term_can_be_created(self, db_session):
        from app.models.academic_term import AcademicTerm

        db_session.add(
            AcademicTerm(
                id="term-real-1",
                institution_id="inst-real",
                code="2026-27-1",
                name="2026-27 Semester 1",
                academic_year="2026-27",
                semester="1",
            )
        )
        await db_session.commit()

    async def test_a_real_slug_can_be_created(self, db_session):
        from app.models.institution import Institution

        db_session.add(
            Institution(
                id="inst-real",
                name="Real School",
                slug="real-school",
                domain="real.edu",
                timezone="Asia/Kolkata",
                status="active",
            )
        )
        await db_session.commit()

    async def test_a_slug_postgres_would_reject_is_rejected_here_too(
        self, db_session
    ):
        """The SQLite mirror is now strict, so the test suite catches it early."""
        from sqlalchemy.exc import IntegrityError

        from app.models.institution import Institution

        db_session.add(
            Institution(
                id="inst-bad",
                name="Bad School",
                slug="bad_school",
                domain="bad.edu",
                timezone="Asia/Kolkata",
                status="active",
            )
        )
        with pytest.raises(IntegrityError):
            await db_session.commit()
