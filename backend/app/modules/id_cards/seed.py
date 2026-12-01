"""Idempotent reference data for the identity-card/RFID domain.

The same function is used by Alembic (Postgres) and by tests (SQLite). It only
inserts rows that are missing, so administrator customisations are preserved.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from typing import Any

import sqlalchemy as sa

HERO_TEMPLATE = {
    "code": "HERO-01",
    "name": "Hero Student ID",
    "audience": "student_hero",
    "palette": {
        "header": "linear-gradient(160deg,#7f1d1d 0%,#dc2626 100%)",
        "body": "#fff8ee",
        "ink": "#431407",
        "accent": "#b91c1c",
    },
    "field_layout": ["name", "rollNumber", "className", "section", "photo", "qr"],
}

# Isolated pink floral theme. Additive: fresh databases and tests get this row,
# while existing tenants receive it from migration 0069.
FLOWER_NEW_ONE_TEMPLATE = {
    "code": "flower_new_one",
    "name": "Flower New One",
    "audience": "student_floral",
    "palette": {
        "header": "#FFE0EB",
        "body": "linear-gradient(160deg, #FFF1F6 0%, #FFE0EB 100%)",
        "ink": "#1B2A4A",
        "accent": "#EC5F93",
    },
    "field_layout": [
        "name", "admissionNo", "className", "fatherName", "village",
        "phone", "category", "photo", "qr",
    ],
}

# code, name, zone_type, location, allowed roles, from, until
ZONES: tuple[tuple[str, str, str, str, tuple[str, ...], str | None, str | None], ...] = (
    ("GATE", "Main Gate", "GATE", "Main entrance", ("student", "faculty"), None, None),
    ("CLASSROOM", "Classroom", "CLASSROOM", "Academic block", ("student", "faculty"), None, None),
    ("LIBRARY", "Library", "LIBRARY", "Central library", ("student", "faculty"), "07:00", "22:00"),
    ("LAB", "Laboratory", "LAB", "Lab block", ("student", "faculty"), "08:00", "18:00"),
    ("BUS", "School Bus", "TRANSPORT", "Campus transit", ("student", "faculty"), None, None),
    ("ENTRANCE", "College Entrance", "ENTRANCE", "Main academic block", ("student", "faculty"), None, None),
)


def _json(value: Any) -> str:
    return json.dumps(value)


def seed_reference_data(connection: sa.Connection, institution_id: str) -> None:
    """Insert missing reference rows for one tenant. Never updates existing rows."""
    for template in (HERO_TEMPLATE, FLOWER_NEW_ONE_TEMPLATE):
        connection.execute(
            sa.text(
                """
                INSERT INTO id_card_templates
                    (institution_id, code, name, audience, palette, field_layout,
                     enabled, version, created_at, updated_at)
                VALUES (:iid, :code, :name, :audience, :palette, :layout,
                        true, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT (institution_id, code, version) DO NOTHING
                """
            ),
            {
                "iid": institution_id,
                "code": template["code"],
                "name": template["name"],
                "audience": template["audience"],
                "palette": _json(template["palette"]),
                "layout": _json(template["field_layout"]),
            },
        )

    for code, name, zone_type, location, roles, allowed_from, allowed_until in ZONES:
        connection.execute(
            sa.text(
                """
                INSERT INTO rfid_zones
                    (institution_id, code, name, zone_type, location, enabled,
                     created_at, updated_at)
                VALUES (:iid, :code, :name, :type, :location, true,
                        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT (institution_id, code) DO NOTHING
                """
            ),
            {"iid": institution_id, "code": code, "name": name,
             "type": zone_type, "location": location},
        )
        zone_id = connection.execute(
            sa.text(
                "SELECT id FROM rfid_zones WHERE institution_id = :iid AND code = :code"
            ),
            {"iid": institution_id, "code": code},
        ).scalar_one()

        device_uid = f"demo-{code.lower()}"
        connection.execute(
            sa.text(
                """
                INSERT INTO rfid_readers
                    (institution_id, device_uid, pairing_secret_hash, label, zone_id,
                     status, created_at, updated_at)
                VALUES (:iid, :device_uid, :secret_hash, :label, :zone_id,
                        'ACTIVE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT (device_uid) DO NOTHING
                """
            ),
            {
                "iid": institution_id,
                "device_uid": device_uid,
                # Unknown, high-entropy secret: seeded readers are placeholders.
                # Provision/rotate a real secret through the admin API before use.
                "secret_hash": hashlib.sha256(secrets.token_urlsafe(32).encode()).hexdigest(),
                "label": f"{name} Reader",
                "zone_id": zone_id,
            },
        )
        connection.execute(
            sa.text(
                """
                INSERT INTO rfid_access_policies
                    (institution_id, zone_id, version, allowed_roles, days_of_week,
                     allowed_from, allowed_until, require_active_card, priority,
                     enabled, created_at)
                VALUES (:iid, :zone_id, 1, :roles, NULL, :from_time, :until_time,
                        true, 0, true, CURRENT_TIMESTAMP)
                ON CONFLICT (zone_id, version) DO NOTHING
                """
            ),
            {"iid": institution_id, "zone_id": zone_id, "roles": _json(list(roles)),
             "from_time": allowed_from, "until_time": allowed_until},
        )
