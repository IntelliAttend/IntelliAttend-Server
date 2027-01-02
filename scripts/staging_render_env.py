#!/usr/bin/env python3
"""Render the staging .env from ENV_FILE_STAGING plus R2 deploy secrets.

Runs on the GitHub runner before the env file is installed on the staging
droplet. Staging uses Cloudflare R2 only: missing secrets fail the deploy, and
the local storage fallback is never emitted.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

STAGING_ADMIN_ORIGIN = "https://school-dev.intelliattend-admin.pages.dev"
STAGING_BUCKET_PREFIX = "intelliattend-staging-"
PRODUCTION_R2_BUCKET = "intelliattend-assets"
PRODUCTION_R2_BUCKETS = frozenset(
    {PRODUCTION_R2_BUCKET, "intelliattend-production-assets"}
)
R2_BUCKET_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")

R2_ENV_VARS = (
    "STAGING_R2_ACCOUNT_ID",
    "STAGING_R2_ACCESS_KEY_ID",
    "STAGING_R2_SECRET_ACCESS_KEY",
    "STAGING_R2_BUCKET_NAME",
)

MANAGED_PREFIXES = (
    "DATABASE_URL=",
    "STORAGE_ADAPTER=",
    "STORAGE_LOCAL_PATH=",
    "R2_ACCOUNT_ID=",
    "R2_ACCESS_KEY_ID=",
    "R2_SECRET_ACCESS_KEY=",
    "R2_BUCKET_NAME=",
    "PUBLIC_APP_URL=",
    "CORS_ORIGINS=",
    "CORS_ORIGIN_REGEX=",
    "GLITCHTIP_DSN=",
)


def validate_staging_r2_env(source: Mapping[str, str]) -> dict[str, str]:
    """Return stripped R2 values or raise ValueError listing what is missing."""
    missing = [
        name for name in R2_ENV_VARS if not str(source.get(name, "")).strip()
    ]
    if missing:
        raise ValueError(
            "Missing staging R2 configuration: " + ", ".join(missing)
        )
    values = {
        name: str(source[name]).strip()
        for name in R2_ENV_VARS
    }
    for name, value in values.items():
        if "\n" in value or "\r" in value:
            raise ValueError(f"{name} must be a single-line value")
    bucket = values["STAGING_R2_BUCKET_NAME"]
    if not R2_BUCKET_PATTERN.match(bucket):
        raise ValueError(
            "STAGING_R2_BUCKET_NAME is not a valid R2 bucket name"
        )
    if bucket in PRODUCTION_R2_BUCKETS or not bucket.startswith(
        STAGING_BUCKET_PREFIX
    ):
        raise ValueError(
            "STAGING_R2_BUCKET_NAME must be a staging-only bucket named "
            f"{STAGING_BUCKET_PREFIX}<purpose>, not production bucket "
            f"{bucket!r}"
        )
    return values


def render_staging_env(
    text: str,
    r2: Mapping[str, str],
    *,
    admin_origin: str = STAGING_ADMIN_ORIGIN,
) -> str:
    """Rewrite managed keys in a staging env file; preserve everything else."""
    values = validate_staging_r2_env(r2)
    origins: list[str] = []
    kept: list[str] = []
    database_url: str | None = None
    for line in text.splitlines():
        if line.startswith("DATABASE_URL="):
            # Staging app runtime must connect as the non-superuser, NOBYPASSRLS role.
            database_url = re.sub(
                r"^(DATABASE_URL=[^:]+://)intelliattend:",
                r"\1intelliattend_app:",
                line,
            )
        elif line.startswith("CORS_ORIGINS="):
            origins.extend(re.findall(r'https?://[^"\s,\]]+', line))
        elif line.startswith(MANAGED_PREFIXES):
            continue
        else:
            kept.append(line)
    if admin_origin not in origins:
        origins.append(admin_origin)

    kept.extend(
        [
            *( [database_url] if database_url else [] ),
            f"PUBLIC_APP_URL={admin_origin}",
            "CORS_ORIGINS=" + json.dumps(origins),
            r"CORS_ORIGIN_REGEX=^https://[a-z0-9-]+\.intelliattend\.app$",
            *([f"GLITCHTIP_DSN={dsn}"] if (dsn := str(r2.get("STAGING_GLITCHTIP_DSN", "")).strip()) else []),
            "STORAGE_ADAPTER=r2",
            f"R2_ACCOUNT_ID={values['STAGING_R2_ACCOUNT_ID']}",
            f"R2_ACCESS_KEY_ID={values['STAGING_R2_ACCESS_KEY_ID']}",
            f"R2_SECRET_ACCESS_KEY={values['STAGING_R2_SECRET_ACCESS_KEY']}",
            f"R2_BUCKET_NAME={values['STAGING_R2_BUCKET_NAME']}",
        ]
    )
    return "\n".join(kept) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only validate the staging R2 environment variables",
    )
    parser.add_argument(
        "--output",
        help="Path to write the rendered staging env file",
    )
    args = parser.parse_args(argv)
    try:
        values = validate_staging_r2_env(os.environ)
        if args.check:
            print(
                "Staging R2 configuration complete: "
                f"bucket={values['STAGING_R2_BUCKET_NAME']}"
            )
            return 0
        if not args.output:
            raise ValueError("--output is required unless --check is used")
        text = os.environ.get("ENV_FILE", "")
        if not text.strip():
            raise ValueError("ENV_FILE is empty; check ENV_FILE_STAGING secret")
        rendered = render_staging_env(text, os.environ)
        Path(args.output).write_text(rendered, encoding="utf-8")
    except ValueError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    print(
        "Staging env rendered: STORAGE_ADAPTER=r2 "
        f"bucket={values['STAGING_R2_BUCKET_NAME']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
