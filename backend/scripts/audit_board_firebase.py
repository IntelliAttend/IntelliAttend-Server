"""
Fleet audit: verify every SmartBoard's Firebase login account still exists.

Background (2026-09-25 incident): boards whose Firebase account was deleted
(by a prior delete_board with Firebase purge) are permanently bricked — the
device's stored email+password return EMAIL_NOT_FOUND and the board is stuck
on the login screen, silent on the network.

Run from backend/ with a valid serviceAccountKey.json:
    python scripts/audit_board_firebase.py
    python scripts/audit_board_firebase.py --all   # include deactivated boards

Exit codes: 0 = all active boards OK, 1 = mismatches found (active boards),
2 = mismatches found only among deactivated boards.
"""

import argparse
import asyncio
import sys

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials
from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.board_profile import BoardProfile
from app.models.user import User

cred = credentials.Certificate("serviceAccountKey.json")
firebase_admin.initialize_app(cred)


async def audit(include_deactivated: bool = False) -> int:
    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            select(User, BoardProfile)
            .outerjoin(BoardProfile, User.id == BoardProfile.user_id)
            .where(User.role == "board")
        )
        if not include_deactivated:
            stmt = stmt.where(User.deleted_at.is_(None), User.is_active.is_(True))
        rows = (await session.execute(stmt)).all()

    problems_active = []
    problems_deactivated = []
    ok = 0
    for user, bp in rows:
        is_active_row = user.deleted_at is None and user.is_active
        board_id = user.id
        email = user.email or ""
        fb_uid = user.firebase_uid or ""

        issue = None
        if not fb_uid:
            issue = "NO_FIREBASE_UID in DB"
        else:
            try:
                fb = firebase_auth.get_user(fb_uid)
                if fb.disabled:
                    issue = f"FIREBASE ACCOUNT DISABLED (uid={fb_uid})"
                elif fb.email and fb.email.lower() != email.lower():
                    issue = (
                        f"FIREBASE EMAIL MISMATCH db={email} firebase={fb.email} "
                        f"(uid={fb_uid})"
                    )
                else:
                    ok += 1
            except firebase_auth.UserNotFoundError:
                issue = f"FIREBASE ACCOUNT DELETED (uid={fb_uid})"
            except firebase_auth.UnexpectedResponseError as e:
                issue = f"FIREBASE LOOKUP ERROR: {e}"

        if issue:
            status = "active" if is_active_row else "deactivated"
            print(f"[{status}] {board_id}  {email}  room={bp.room_id if bp else '?'}  ->  {issue}")
            if is_active_row:
                problems_active.append((board_id, issue))
            else:
                problems_deactivated.append((board_id, issue))

    print(
        f"\nAudit complete: {len(rows)} boards checked, {ok} OK, "
        f"{len(problems_active)} active problems, {len(problems_deactivated)} deactivated problems."
    )

    for board_id, issue in problems_active:
        print(f"  FIX REQUIRED (active): {board_id} — {issue}")

    if problems_active:
        return 1
    if problems_deactivated:
        return 2
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all",
        action="store_true",
        help="Also audit deactivated/soft-deleted boards (default: active only)",
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(audit(include_deactivated=args.all)))
