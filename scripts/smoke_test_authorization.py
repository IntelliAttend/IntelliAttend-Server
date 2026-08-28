#!/usr/bin/env python3
"""
Smoke-test: Authorization per role.

Run against the production API:
  python3 scripts/smoke_test_authorization.py --api https://api.intelliattend.app

Requires: pip install httpx
"""

import argparse
import sys
from typing import Any

import httpx


def get_token(api: str, email: str, password: str) -> str | None:
    """Sign in via Firebase REST API and return ID token."""
    import json
    firebase_api_key = ""  # Set via --firebase-key or env
    import os
    firebase_api_key = firebase_api_key or os.environ.get("FIREBASE_API_KEY", "")
    if not firebase_api_key:
        print("  SKIP (no FIREBASE_API_KEY)")
        return None

    resp = httpx.post(
        f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={firebase_api_key}",
        json={"email": email, "password": password, "returnSecureToken": True},
        timeout=15,
    )
    if resp.status_code == 200:
        return resp.json().get("idToken")
    print(f"  FAIL login: {resp.status_code} {resp.text[:200]}")
    return None


def get_permissions(api: str, token: str) -> dict[str, Any] | None:
    """Call GET /api/v1/auth/permissions."""
    resp = httpx.get(
        f"{api}/api/v1/auth/permissions",
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )
    if resp.status_code == 200:
        return resp.json()
    print(f"  FAIL permissions: {resp.status_code} {resp.text[:200]}")
    return None


def test_endpoint(api: str, token: str, method: str, path: str, expect: int) -> bool:
    """Test a single endpoint and check status code."""
    url = f"{api}{path}"
    resp = httpx.request(method, url, headers={"Authorization": f"Bearer {token}"}, timeout=15)
    ok = resp.status_code == expect
    status = "PASS" if ok else "FAIL"
    print(f"  {status} {method} {path} → {resp.status_code} (expected {expect})")
    return ok


ROLES = {
    "principal": {
        "email": "principal@intelliattend.app",
        "password": "",  # Set via env or interactive
        "can": [
            ("GET", "/api/v1/auth/permissions", 200),
            ("GET", "/api/v1/students", 200),
            ("GET", "/api/v1/faculty", 200),
            ("GET", "/api/v1/sessions", 200),
            ("GET", "/api/v1/departments", 200),
            ("GET", "/api/v1/reports/attendance", 200),
            ("GET", "/api/v1/leaves", 200),
        ],
        "cannot": [],
    },
    "hod": {
        "email": "hod@intelliattend.app",
        "password": "",
        "can": [
            ("GET", "/api/v1/auth/permissions", 200),
            ("GET", "/api/v1/departments", 200),
        ],
        "cannot": [
            ("GET", "/api/v1/admin/config", 403),
        ],
    },
    "faculty": {
        "email": "faculty@intelliattend.app",
        "password": "",
        "can": [
            ("GET", "/api/v1/auth/permissions", 200),
            ("GET", "/api/v1/sessions", 200),
        ],
        "cannot": [
            ("GET", "/api/v1/students?page=1&size=100", 403),
            ("GET", "/api/v1/admin/config", 403),
        ],
    },
    "student": {
        "email": "student@intelliattend.app",
        "password": "",
        "can": [
            ("GET", "/api/v1/auth/permissions", 200),
        ],
        "cannot": [
            ("GET", "/api/v1/faculty", 403),
            ("GET", "/api/v1/admin/config", 403),
            ("POST", "/api/v1/sessions", 403),
        ],
    },
}


def main():
    parser = argparse.ArgumentParser(description="Smoke-test authorization per role")
    parser.add_argument("--api", required=True, help="Base API URL (e.g., https://api.intelliattend.app)")
    parser.add_argument("--firebase-key", help="Firebase Web API key for test sign-in")
    args = parser.parse_args()

    import os
    if args.firebase_key:
        os.environ["FIREBASE_API_KEY"] = args.firebase_key

    total_pass = 0
    total_fail = 0

    for role_name, role_config in ROLES.items():
        print(f"\n{'='*60}")
        print(f"ROLE: {role_name}")
        print(f"{'='*60}")

        email = role_config["email"]
        password = role_config["password"]
        if not password:
            password = os.environ.get(f"TEST_{role_name.upper()}_PASSWORD", "")
            if not password:
                print(f"  SKIP (no password set for {role_name})")
                continue

        token = get_token(args.api, email, password)
        if not token:
            total_fail += 1
            continue

        # Check permissions endpoint
        perm_data = get_permissions(args.api, token)
        if perm_data:
            print(f"  Permissions: {len(perm_data.get('permissions', []))} granted")
            print(f"  Role: {perm_data.get('role')}")
            total_pass += 1
        else:
            total_fail += 1

        # Test allowed endpoints
        for method, path, expect in role_config["can"]:
            if test_endpoint(args.api, token, method, path, expect):
                total_pass += 1
            else:
                total_fail += 1

        # Test forbidden endpoints
        for method, path, expect in role_config["cannot"]:
            if test_endpoint(args.api, token, method, path, expect):
                total_pass += 1
            else:
                total_fail += 1

    print(f"\n{'='*60}")
    print(f"RESULTS: {total_pass} passed, {total_fail} failed")
    print(f"{'='*60}")

    sys.exit(1 if total_fail > 0 else 0)


if __name__ == "__main__":
    main()
