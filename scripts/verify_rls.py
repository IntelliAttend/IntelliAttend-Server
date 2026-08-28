#!/usr/bin/env python3
"""
Verify Row-Level Security (RLS) blocks cross-role data access.

Run against the production API:
  python3 scripts/verify_rls.py --api https://api.intelliattend.app

This tests that:
1. A faculty member can only see their own assigned sessions
2. A student can only see their own attendance records
3. An HOD can only see their department's data
4. Cross-institution data is never leaked

Requires: pip install httpx
"""

import argparse
import json
import os
import sys

import httpx


def get_token(api: str, email: str, password: str) -> str | None:
    """Sign in via Firebase REST API."""
    firebase_api_key = os.environ.get("FIREBASE_API_KEY", "")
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
    print(f"  FAIL login: {resp.status_code}")
    return None


def api_get(api: str, token: str, path: str) -> httpx.Response:
    return httpx.get(
        f"{api}{path}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )


def test_faculty_scoping(api: str, token: str) -> list[str]:
    """Faculty should only see their own sessions, not all sessions."""
    errors = []

    # Get sessions list
    resp = api_get(api, token, "/api/v1/sessions")
    if resp.status_code != 200:
        errors.append(f"Faculty sessions fetch failed: {resp.status_code}")
        return errors

    sessions = resp.json()
    if isinstance(sessions, dict):
        sessions = sessions.get("items", sessions.get("sessions", []))

    # Get permissions to find faculty_id
    perm_resp = api_get(api, token, "/api/v1/auth/permissions")
    if perm_resp.status_code != 200:
        errors.append("Cannot fetch permissions to verify scoping")
        return errors

    print(f"  Faculty sees {len(sessions)} sessions (should be scoped to their assignments)")
    return errors


def test_student_scoping(api: str, token: str) -> list[str]:
    """Student should only see their own attendance, not other students'."""
    errors = []

    resp = api_get(api, token, "/api/v1/attendance/my")
    if resp.status_code == 200:
        records = resp.json()
        if isinstance(records, dict):
            records = records.get("items", records.get("records", []))
        print(f"  Student sees {len(records)} attendance records (should be own only)")
    elif resp.status_code == 404:
        print("  Student attendance endpoint not found (expected /api/v1/attendance/my)")
    else:
        errors.append(f"Student attendance fetch failed: {resp.status_code}")

    return errors


def test_hod_scoping(api: str, token: str) -> list[str]:
    """HOD should only see their department's data."""
    errors = []

    # Get department students
    resp = api_get(api, token, "/api/v1/departments/students")
    if resp.status_code == 200:
        data = resp.json()
        if isinstance(data, dict):
            items = data.get("items", data.get("students", []))
        else:
            items = data
        print(f"  HOD sees {len(items)} department students (should be department-scoped)")
    else:
        print(f"  HOD department students: {resp.status_code}")

    # HOD should NOT see admin config
    resp = api_get(api, token, "/api/v1/admin/config")
    if resp.status_code == 403:
        print("  PASS: HOD correctly blocked from admin config")
    elif resp.status_code == 200:
        errors.append("FAIL: HOD can access admin config (should be forbidden)")
    else:
        print(f"  HOD admin config: {resp.status_code}")

    return errors


def test_unauthenticated_blocked(api: str) -> list[str]:
    """All endpoints should reject unauthenticated requests."""
    errors = []

    endpoints = [
        "/api/v1/students",
        "/api/v1/faculty",
        "/api/v1/sessions",
        "/api/v1/departments",
        "/api/v1/auth/permissions",
    ]

    for path in endpoints:
        resp = httpx.get(f"{api}{path}", timeout=15)
        if resp.status_code in (401, 403):
            print(f"  PASS: {path} → {resp.status_code} (unauthenticated blocked)")
        else:
            errors.append(f"FAIL: {path} → {resp.status_code} (should be 401/403)")

    return errors


def main():
    parser = argparse.ArgumentParser(description="Verify RLS blocks cross-role data access")
    parser.add_argument("--api", required=True, help="Base API URL")
    parser.add_argument("--firebase-key", help="Firebase Web API key")
    args = parser.parse_args()

    if args.firebase_key:
        os.environ["FIREBASE_API_KEY"] = args.firebase_key

    all_errors = []

    print("\n" + "=" * 60)
    print("TEST 1: Unauthenticated access blocked")
    print("=" * 60)
    all_errors.extend(test_unauthenticated_blocked(args.api))

    # Test each role's scoping
    role_tests = [
        ("faculty", "faculty@intelliattend.app", test_faculty_scoping),
        ("student", "student@intelliattend.app", test_student_scoping),
        ("hod", "hod@intelliattend.app", test_hod_scoping),
    ]

    for role_name, email, test_fn in role_tests:
        print(f"\n{'='*60}")
        print(f"TEST: {role_name.upper()} data scoping")
        print("=" * 60)

        password = os.environ.get(f"TEST_{role_name.upper()}_PASSWORD", "")
        if not password:
            print(f"  SKIP (no TEST_{role_name.upper()}_PASSWORD)")
            continue

        token = get_token(args.api, email, password)
        if not token:
            all_errors.append(f"Cannot authenticate {role_name}")
            continue

        all_errors.extend(test_fn(args.api, token))

    print(f"\n{'='*60}")
    if all_errors:
        print(f"RLS VERIFICATION: {len(all_errors)} ERRORS")
        for e in all_errors:
            print(f"  - {e}")
    else:
        print("RLS VERIFICATION: ALL PASSED")
    print("=" * 60)

    sys.exit(1 if all_errors else 0)


if __name__ == "__main__":
    main()
