"""The examination-category vocabulary, grouped by institution archetype.

An examination category is what the Examination Setup ``Category`` dropdown
offers. The list is *not* the same for every tenant: a K-12 school sets
Formative and Summative Assessments, Periodic Tests and Board Examinations,
while a college or university sets Mid-Term, Semester, Supplementary and Viva
Voce examinations. This module is the single source of truth for that
vocabulary, keyed by the institution's ``institution_type``
(``k12`` / ``coaching`` -> school; ``college`` / ``university`` -> college).

Why it lives here and not in the database: the categories are a *shared
vocabulary*, not tenant master data. A tenant never edits them; they are
derived from the archetype the platform already records on ``institutions``.
The model imports :data:`EXAM_CATEGORY_VALUES` for its CHECK constraint, the
API validates writes against the same tuple, and
``GET /api/v1/exam-setup/categories`` serves the labels to the console, so the
list is defined exactly once.

The vocabulary is additive over the original eight categories
(:data:`LEGACY_EXAM_CATEGORY_OPTIONS`). Those values are kept so every
examination created before this catalogue still validates and still renders a
label; nothing is rewritten.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExamCategoryOption:
    """One selectable category: a stable ``value`` and a display ``label``."""

    value: str
    label: str


#: School (K-12 and coaching) categories.
SCHOOL_EXAM_CATEGORY_OPTIONS: tuple[ExamCategoryOption, ...] = (
    ExamCategoryOption("formative_assessment", "Formative Assessment (FA)"),
    ExamCategoryOption("summative_assessment", "Summative Assessment (SA)"),
    ExamCategoryOption("unit_test", "Unit Test"),
    ExamCategoryOption("periodic_test", "Periodic Test"),
    ExamCategoryOption("quarterly_examination", "Quarterly Examination"),
    ExamCategoryOption("half_yearly_examination", "Half-Yearly Examination"),
    ExamCategoryOption("annual_examination", "Annual Examination"),
    ExamCategoryOption("pre_board_examination", "Pre-Board Examination"),
    ExamCategoryOption("board_examination", "Board Examination"),
    ExamCategoryOption("practical_examination", "Practical Examination"),
)

#: College and university categories.
COLLEGE_EXAM_CATEGORY_OPTIONS: tuple[ExamCategoryOption, ...] = (
    ExamCategoryOption("mid_term_examination", "Mid-Term Examination"),
    ExamCategoryOption("internal_assessment", "Internal Assessment"),
    ExamCategoryOption("semester_examination", "Semester Examination"),
    ExamCategoryOption("end_semester_examination", "End-Semester Examination"),
    ExamCategoryOption("supplementary_examination", "Supplementary Examination"),
    ExamCategoryOption("backlog_examination", "Backlog Examination"),
    ExamCategoryOption("improvement_examination", "Improvement Examination"),
    ExamCategoryOption("re_examination", "Re-Examination"),
    ExamCategoryOption("practical_examination", "Practical Examination"),
    ExamCategoryOption("viva_voce", "Viva Voce"),
)

#: The original category vocabulary. Retained so pre-existing examinations
#: keep validating and keep a human label. ``internal_assessment`` is also
#: still offered to colleges; ``practical`` is superseded by
#: ``practical_examination`` and is only kept for old rows.
LEGACY_EXAM_CATEGORY_OPTIONS: tuple[ExamCategoryOption, ...] = (
    ExamCategoryOption("internal_assessment", "Internal Assessment"),
    ExamCategoryOption("mid_term", "Mid term"),
    ExamCategoryOption("semester_end", "Semester end"),
    ExamCategoryOption("supplementary", "Supplementary"),
    ExamCategoryOption("backlog", "Backlog"),
    ExamCategoryOption("model", "Model"),
    ExamCategoryOption("practical", "Practical"),
    ExamCategoryOption("school", "School examination"),
)

#: Institution types whose examination system is the school system. Kept in
#: step with ``defaultAudienceForInstitution`` in the console.
_SCHOOL_INSTITUTION_TYPES = ("k12", "coaching")


def exam_audience_for_institution_type(institution_type: str | None) -> str:
    """Map an ``institutions.institution_type`` to ``"school"`` or ``"college"``."""
    if institution_type in _SCHOOL_INSTITUTION_TYPES:
        return "school"
    return "college"


def options_for_audience(audience: str) -> tuple[ExamCategoryOption, ...]:
    """The offered categories for an examination system."""
    if audience == "school":
        return SCHOOL_EXAM_CATEGORY_OPTIONS
    return COLLEGE_EXAM_CATEGORY_OPTIONS


def categories_for_institution_type(
    institution_type: str | None,
) -> tuple[ExamCategoryOption, ...]:
    """The categories a tenant of this type may choose from."""
    return options_for_audience(exam_audience_for_institution_type(institution_type))


def all_exam_category_options() -> tuple[ExamCategoryOption, ...]:
    """Every known category, de-duplicated by value, for label lookups."""
    seen: dict[str, ExamCategoryOption] = {}
    for option in (
        *SCHOOL_EXAM_CATEGORY_OPTIONS,
        *COLLEGE_EXAM_CATEGORY_OPTIONS,
        *LEGACY_EXAM_CATEGORY_OPTIONS,
    ):
        seen.setdefault(option.value, option)
    return tuple(seen.values())


def exam_category_labels() -> dict[str, str]:
    """``value -> label`` for every known category, legacy included."""
    return {option.value: option.label for option in all_exam_category_options()}


#: Every value the ``examinations.category`` CHECK accepts. The model builds
#: its constraint from this; the API validators reuse it too.
EXAM_CATEGORY_VALUES: tuple[str, ...] = tuple(
    option.value for option in all_exam_category_options()
)


__all__ = [
    "COLLEGE_EXAM_CATEGORY_OPTIONS",
    "EXAM_CATEGORY_VALUES",
    "LEGACY_EXAM_CATEGORY_OPTIONS",
    "SCHOOL_EXAM_CATEGORY_OPTIONS",
    "ExamCategoryOption",
    "all_exam_category_options",
    "categories_for_institution_type",
    "exam_audience_for_institution_type",
    "exam_category_labels",
    "options_for_audience",
]
