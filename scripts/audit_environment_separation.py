#!/usr/bin/env python3
"""Audit: dev/staging must never reference production Firebase or data.

Run locally with `python3 scripts/audit_environment_separation.py` and in CI
(ci.yml). Also scans tracked docs for plaintext credential values. Exits
non-zero with a list of violations. This is a guardrail, not
a substitute for separate Firebase projects and keys — see
docs/architecture/ENVIRONMENT_SEPARATION.md.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PROD_FIREBASE_PROJECT = "intelliattend-a2564"
PROD_DB_NAME = "intelliattend_school"
PROD_R2_BUCKET = "intelliattend-assets"

# Files that developers copy, read, or run outside production.
DEV_FACING_FILES = [
    ".env.example",
    ".env.dev.example",
    "backend/.env.example",
    "backend/.env.staging.example",
    "backend/tests/conftest.py",
    "backend/app/core/firebase.py",
    "backend/app/core/config.py",
    "docker-compose.dev.yml",
    "docker-compose.local.yml",
    "docker-compose.staging.yml",
    "README-STAGING.md",
    "LOCAL-DEV-SETUP.md",
]

DEV_COMPOSE_FILES = [
    "docker-compose.dev.yml",
    "docker-compose.local.yml",
    "docker-compose.staging.yml",
]

# Long hex values assigned to credential-looking names in documentation.
CREDENTIAL_VALUE = re.compile(
    r"\b(R2_SECRET_ACCESS_KEY|R2_ACCESS_KEY_ID|R2_ACCOUNT_ID|JWT_SECRET|"
    r"RESET_TOKEN_SECRET|QR_SECRET_KEY|METRICS_AUTH_TOKEN|API_KEY|SECRET_KEY|"
    r"PASSWORD)\b\s*[:=]\s*[`\"']?([0-9a-f]{24,})",
    re.IGNORECASE,
)


def main() -> int:
    errors: list[str] = []

    for rel in DEV_FACING_FILES:
        path = ROOT / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if PROD_FIREBASE_PROJECT in text:
            errors.append(f"{rel}: references production Firebase project {PROD_FIREBASE_PROJECT}")
        if re.search(
            rf"R2_BUCKET_NAME\s*=\s*[\"']?{re.escape(PROD_R2_BUCKET)}[\"']?(?:\s|$)",
            text,
        ):
            errors.append(f"{rel}: points staging/dev at production R2 bucket {PROD_R2_BUCKET}")

    for rel in DEV_COMPOSE_FILES:
        path = ROOT / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(rf"POSTGRES_DB:\s*{re.escape(PROD_DB_NAME)}\s*$", text, re.MULTILINE):
            errors.append(f"{rel}: uses production database name {PROD_DB_NAME}")

    tracked = subprocess.check_output(
        ["git", "ls-files"], cwd=ROOT, text=True
    ).splitlines()
    for rel in tracked:
        lower = rel.lower()
        if lower.endswith("serviceaccountkey.json"):
            errors.append(f"{rel}: Firebase service account key is tracked by Git")
        if lower.endswith(".dump") or lower.endswith(".sql.gz"):
            errors.append(f"{rel}: database dump is tracked by Git")

        if lower.endswith(".md"):
            path = ROOT / rel
            if path.exists():
                text = path.read_text(encoding="utf-8", errors="replace")
                for match in CREDENTIAL_VALUE.finditer(text):
                    errors.append(
                        f"{rel}: plaintext credential value for {match.group(1)}"
                    )

    if errors:
        print("ENVIRONMENT SEPARATION AUDIT FAILED:")
        for error in errors:
            print(f"  - {error}")
        return 1

    print("ENVIRONMENT SEPARATION AUDIT PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
