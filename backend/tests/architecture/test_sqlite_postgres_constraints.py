"""SQLite and PostgreSQL must agree about the same row.

The unit suite runs on SQLite. Production runs on PostgreSQL. Where a
table's constraints are written twice - once in the model, once in the
migration - the two can drift, and the drift is invisible until a
production insert fails.

Three have drifted, in three different directions:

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

- `institutions.status`. PostgreSQL wanted the three old states; the
  lifecycle wanted seven. A tenant in `provisioning` would have been
  accepted by the model and refused by the database.

This test states the PostgreSQL rules as data and checks the SQLite
mirror against them, so the next drift fails here instead of in a
customer's database.

    python -m pytest tests/architecture/test_sqlite_postgres_constraints.py -v
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pytest
from sqlalchemy import Column, MetaData, String, Table, create_engine
from sqlalchemy.exc import IntegrityError


@dataclass(frozen=True)
class Rule:
    """One constraint, stated the way PostgreSQL states it."""

    table: str
    column: str
    constraint: str
    source: str
    #: "regex" - the PostgreSQL expression is a regular expression.
    #: "in"    - the PostgreSQL expression is an IN-list.
    kind: str = "regex"
    pattern: str | None = None
    allowed: tuple[str, ...] = ()
    #: The values to try. Defaults to a shared spread.
    candidates: tuple[str, ...] = field(default=())

    def postgres_accepts(self, value: str) -> bool:
        if self.kind == "regex":
            assert self.pattern is not None
            return bool(re.compile(self.pattern).match(value))
        assert self.kind == "in"
        return value in self.allowed


#: The authoritative PostgreSQL rules, taken from the migrations.
POSTGRES_RULES = [
    Rule(
        table="institutions",
        column="slug",
        constraint="ck_institutions_slug_format",
        source="migration 0043",
        kind="regex",
        pattern=r"^[a-z][a-z0-9-]{2,31}$",
    ),
    Rule(
        table="academic_terms",
        column="academic_year",
        constraint="ck_academic_terms_academic_year",
        source="migration 0048",
        kind="regex",
        pattern=r"^[0-9]{4}-[0-9]{2}$",
    ),
    Rule(
        table="institutions",
        column="status",
        constraint="ck_institutions_status",
        source="migration 0069",
        kind="in",
        allowed=(
            "provisioning",
            "configuring",
            "validating",
            "active",
            "suspended",
            "exiting",
            "archived",
        ),
    ),
]

#: Values to try for the shape rules. The intended shape, the shapes just
#: outside it, and the shapes a human would actually type.
SHAPE_CANDIDATES = (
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
)

#: Values to try for the lifecycle vocabulary. Every real state, and the
#: near-misses a person or a stale client would send.
STATUS_CANDIDATES = (
    "provisioning",
    "configuring",
    "validating",
    "active",
    "suspended",
    "exiting",
    "archived",
    "provision",
    "config",
    "validate",
    "ACTIVE",
    "Active",
    "live",
    "unknown",
    "pending",
    "onboarding",
    "offboarding",
    "",
    " ",
    "active ",
    " archived",
    "archived;",
    "active\n",
    "suspended\n",
    "none",
    "null",
    "deleted",
    "disabled",
)


def candidates_for(rule: Rule) -> tuple[str, ...]:
    if rule.candidates:
        return rule.candidates
    if rule.kind == "in":
        return STATUS_CANDIDATES
    return SHAPE_CANDIDATES


@pytest.fixture
def engine():
    e = create_engine("sqlite://")
    yield e
    e.dispose()


def _probe_table(engine, rule: Rule):
    """A one-column table carrying the real table's CHECK constraints.

    The constraints are copied from the shipped model, so the test
    exercises the definition that actually runs - not a transcription of
    it.
    """
    from sqlalchemy import CheckConstraint

    from app.models.base import Base

    metadata = MetaData()
    probe = Table(
        f"probe_{rule.table}_{rule.column}",
        metadata,
        Column("id", String(40), primary_key=True),
        Column(rule.column, String(40), nullable=False),
    )

    real = Base.metadata.tables[rule.table]
    for constraint in real.constraints:
        if not constraint.name:
            continue
        # Only the constraint under test: the others reference columns this
        # probe table does not have.
        if not constraint.name.endswith(rule.constraint):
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

    @pytest.mark.parametrize("rule", POSTGRES_RULES, ids=lambda r: f"{r.table}.{r.column}")
    def test_the_mirror_exists_in_the_model(self, rule: Rule):
        from app.models.base import Base

        tbl = Base.metadata.tables[rule.table]
        # SQLAlchemy namespaces a constraint name with its table name when it
        # creates the table, so the model says
        # "academic_terms_ck_academic_terms_academic_year" where the
        # migration says "ck_academic_terms_academic_year". Match on the
        # suffix: the NAME is a label, the BEHAVIOUR is the constraint.
        names = {c.name for c in tbl.constraints}
        assert any(n.endswith(rule.constraint) for n in names), (
            f"{rule.table}.{rule.constraint} is missing from the model. "
            f"The PostgreSQL constraint comes from {rule.source} and the SQLite "
            "mirror has to exist for the test suite to enforce it. "
            f"Found: {sorted(names)}"
        )

    @pytest.mark.parametrize("rule", POSTGRES_RULES, ids=lambda r: f"{r.table}.{r.column}")
    def test_sqlite_agrees_with_postgres(self, engine, rule: Rule):
        """The whole point: the same values, accepted or rejected, on both.

        A value is accepted by SQLite if the insert does not raise, and by
        PostgreSQL if the rule says so. They must agree on every value
        tried.
        """
        probe = _probe_table(engine, rule)
        column = rule.column

        for index, value in enumerate(candidates_for(rule)):
            sqlite_ok = self._sqlite_accepts(engine, probe, column, value, index)
            postgres_ok = rule.postgres_accepts(value)
            assert sqlite_ok == postgres_ok, (
                f"{rule.table}.{column} = {value!r}: SQLite says "
                f"{'accept' if sqlite_ok else 'reject'}, PostgreSQL says "
                f"{'accept' if postgres_ok else 'reject'}. The two must agree "
                f"(PostgreSQL rule from {rule.source})."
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


class TestTheAutoincrementKeysWorkOnSqlite:
    """SQLite only aliases the rowid for `INTEGER PRIMARY KEY`.

    A `BIGINT PRIMARY KEY` there does **not** autoincrement: the insert
    fails with "NOT NULL constraint failed: <table>.id". PostgreSQL is
    perfectly happy with BIGINT, so this is invisible in production and
    fatal in the test suite - which is where the whole suite runs.

    Seven tables were in that state, which meant no test could insert into
    them: `attendance_records`, `board_drift_logs`, `board_heartbeats`,
    `board_profiles`, `board_update_logs` and `faculty_profiles`. They
    were, in effect, untested.
    """

    def test_every_autoincrement_key_is_an_integer_on_sqlite(self):
        from sqlalchemy.dialects import sqlite

        from app.models.base import Base

        dialect = sqlite.dialect()
        offenders: list[str] = []
        for name, table in Base.metadata.tables.items():
            for column in table.primary_key.columns:
                if column.autoincrement is False:
                    continue
                if column.type.__class__.__name__ != "BigInteger":
                    continue
                # What SQLite will actually be told to create.
                rendered = column.type.compile(dialect=dialect)
                if rendered.strip().upper() != "INTEGER":
                    offenders.append(f"{name}.{column.name} -> {rendered}")

        assert not offenders, (
            "These autoincrementing primary keys are BIGINT on SQLite, so "
            "SQLite will not generate an id for them and every insert will "
            "fail with a NOT NULL error. Use "
            'BigInteger().with_variant(Integer, "sqlite"). '
            + "; ".join(offenders)
        )

    async def test_a_row_can_be_inserted_without_an_explicit_id(
        self, db_session
    ):
        """The behaviour, not just the declaration."""
        from app.models.faculty_profile import FacultyProfile
        from app.models.user import User

        db_session.add(
            User(
                id="usr-auto-1",
                institution_id="inst-auto",
                email="auto@example.edu",
                role="faculty",
                name="Auto",
            )
        )
        db_session.add(
            FacultyProfile(
                user_id="usr-auto-1",
                institution_id="inst-auto",
                designation="Teacher",
            )
        )
        await db_session.commit()


class TestTheRealValuesWork:
    """The values the product actually uses must be insertable."""

    async def test_a_real_academic_term_can_be_created(self, db_session):
        from app.models.academic_term import AcademicTerm

        db_session.add(
            AcademicTerm(status="active", 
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

    @pytest.mark.parametrize(
        "state",
        [
            "provisioning",
            "configuring",
            "validating",
            "active",
            "suspended",
            "exiting",
            "archived",
        ],
    )
    async def test_every_lifecycle_state_can_be_stored(self, db_session, state):
        """The whole lifecycle vocabulary must be storable in the model.

        The production database gets the same list from migration 0069; the
        parity test above checks the two lists agree.
        """
        from app.models.institution import Institution

        db_session.add(
            Institution(
                id=f"inst-{state}",
                name=f"School {state}",
                slug=f"school-{state}",
                domain=f"{state}.edu",
                timezone="Asia/Kolkata",
                status=state,
            )
        )
        await db_session.commit()

    async def test_a_state_outside_the_lifecycle_is_refused(self, db_session):
        from sqlalchemy.exc import IntegrityError

        from app.models.institution import Institution

        db_session.add(
            Institution(
                id="inst-nonsense",
                name="Nonsense",
                slug="nonsense",
                domain="nonsense.edu",
                timezone="Asia/Kolkata",
                status="onboarding",
            )
        )
        with pytest.raises(IntegrityError):
            await db_session.commit()
