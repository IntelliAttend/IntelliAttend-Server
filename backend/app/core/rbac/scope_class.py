"""Roles — what a person may do, and how far that reaches.

A role is a named bundle of permissions that an **institution** defines.
It is data, not code: the platform owns the permission catalogue (a
permission no route enforces is a promise the system cannot keep), and the
institution owns the roles — their names, which permissions they carry,
and who holds them.

Two kinds of role:

* a **system role** — seeded per institution from the platform's own
  catalogue (``principal``, ``hod``, ``faculty``, …). These exist so a new
  institution starts with a workable set, and they are marked
  ``is_system`` so the console can show them as the platform's suggestion
  rather than the institution's invention.
* an **institution role** — one the institution created. A dean, a
  registrar, an accounts officer, an exam cell. The name is free; the
  permissions are drawn from the catalogue.

A person may hold **several roles**, each with its own scope. A dean of
computer science and a dean of electronics are one role and two
assignments, which is what makes the scope belong to the *assignment*
rather than to the role definition.

Scope classes
-------------
``self``          only their own records
``class``         the classes they are allocated to
``department``    one department
``program``       one programme
``campus``        one campus
``institution``   the whole campus
``platform``      across campuses - platform operators only (I5)
"""

from __future__ import annotations

from enum import StrEnum


class ScopeClass(StrEnum):
    """How far a role reaches."""

    SELF = "self"
    CLASS = "class"
    DEPARTMENT = "department"
    PROGRAM = "program"
    CAMPUS = "campus"
    INSTITUTION = "institution"
    PLATFORM = "platform"


#: Scope classes that may be narrowed by an assignment's scope.
SCOPED_CLASSES: frozenset[ScopeClass] = frozenset(
    {
        ScopeClass.CLASS,
        ScopeClass.DEPARTMENT,
        ScopeClass.PROGRAM,
        ScopeClass.CAMPUS,
    }
)

#: The scope types an assignment may point at, matching the scope chain in
#: INSTITUTION_MODEL.md §4.
ASSIGNMENT_SCOPE_TYPES: frozenset[str] = frozenset(
    {"department", "section", "program", "campus", "hostel", "stock_location"}
)

__all__ = [
    "ASSIGNMENT_SCOPE_TYPES",
    "SCOPED_CLASSES",
    "ScopeClass",
]
