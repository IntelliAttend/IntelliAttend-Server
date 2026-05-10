#!/usr/bin/env python3
"""
Nightly Attendance Reconciliation Job.

Compares Redis present_students:{session_id} sets against Firestore's
student_attendance collection to detect and repair silently dropped records.

Run as:
    python -m scripts.reconcile_attendance              # dry-run (default)
    python -m scripts.reconcile_attendance --apply       # repair missing records
    python -m scripts.reconcile_attendance --session abc # single session

Schedule: Cloud Scheduler, 2:00 AM daily
    # via gcloud CLI or deploy-cron.yml
    gcloud scheduler jobs create pubsub reconcile-attendance \
        --schedule="0 2 * * *" \
        --topic=reconcile-attendance \
        --message-body='{"apply": true}'
"""

import argparse
import asyncio
import json
import logging
import sys
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("reconcile_attendance")

REDIS_PRESENT_PREFIX = "present_students:"

# ── Helpers ───────────────────────────────────────────────────────────────────


async def _get_redis():
    from app.core.redis import init_redis, redis_client

    if redis_client is None:
        await init_redis()
    return redis_client


async def _get_firestore():
    from app.core.firebase import db

    return db


async def reconcile_session(
    session_id: str,
    redis,
    db,
    apply: bool = False,
) -> dict:
    """
    Compare Redis present_students:{session_id} against Firestore.
    Returns stats for one session.
    """
    present_key = f"{REDIS_PRESENT_PREFIX}{session_id}"
    student_ids = await redis.smembers(present_key)
    if not student_ids:
        return {"session_id": session_id, "in_redis": 0, "in_firestore": 0, "missing": 0, "repaired": 0}

    in_firestore = 0
    missing = []
    for sid in student_ids:
        audit_id = f"{session_id}_{sid}"
        doc = await db.collection("student_attendance").document(audit_id).get()
        if doc.exists:
            in_firestore += 1
        else:
            missing.append(sid)

    repaired = 0
    if missing and apply:
        batch = db.batch()
        for sid in missing:
            master_ref = db.collection("student_attendance").document(f"{session_id}_{sid}")
            batch.set(master_ref, {
                "session_id": session_id,
                "student_id": sid,
                "scanned_at": "RECONCILED",
                "trust_score": "N/A",
                "device_fingerprint": "SYSTEM_RECOVERY",
            })

            sentinel_ref = (
                db.collection("ActiveSessions").document(session_id)
                .collection("Attendance").document(sid)
            )
            batch.set(sentinel_ref, {
                "status": "PRESENT",
                "scanned_at": "RECONCILED",
                "trust_score": "N/A",
            })

        await batch.commit()
        repaired = len(missing)
        logger.info("Session %s: dual-wrote %d missing records", session_id, repaired)

    return {
        "session_id": session_id,
        "in_redis": len(student_ids),
        "in_firestore": in_firestore,
        "missing": len(missing),
        "repaired": repaired,
    }


async def main():
    parser = argparse.ArgumentParser(description="Reconcile attendance records")
    parser.add_argument("--apply", action="store_true", help="Repair missing records")
    parser.add_argument("--session", type=str, default=None, help="Single session ID")
    args = parser.parse_args()

    redis = await _get_redis()
    if not redis:
        logger.error("Redis unavailable — cannot reconcile")
        sys.exit(1)

    db = await _get_firestore()

    if args.session:
        results = [await reconcile_session(args.session, redis, db, apply=args.apply)]
    else:
        # SCAN over present_students:* keys (non-blocking)
        cursor = 0
        session_ids = []
        while True:
            cursor, keys = await redis.scan(cursor=cursor, match=f"{REDIS_PRESENT_PREFIX}*", count=100)
            for key in keys:
                sid = key[len(REDIS_PRESENT_PREFIX):]
                session_ids.append(sid)
            if cursor == 0:
                break

        logger.info("Found %d sessions in Redis", len(session_ids))
        results = []
        for sid in session_ids:
            r = await reconcile_session(sid, redis, db, apply=args.apply)
            results.append(r)

    # Summary
    total_redis = sum(r["in_redis"] for r in results)
    total_firestore = sum(r["in_firestore"] for r in results)
    total_missing = sum(r["missing"] for r in results)
    total_repaired = sum(r["repaired"] for r in results)

    print(f"\n{'='*60}")
    print(f"Reconciliation {'(DRY-RUN)' if not args.apply else '(APPLIED)'}")
    print(f"{'='*60}")
    print(f"Sessions scanned:    {len(results)}")
    print(f"Students in Redis:   {total_redis}")
    print(f"Students in Firestore: {total_firestore}")
    print(f"Missing records:     {total_missing}")
    print(f"Repaired:            {total_repaired}")
    drift = total_redis - total_firestore
    if drift > 0 and not args.apply:
        print(f"\n⚠️  DRIFT DETECTED: {drift} records missing from Firestore")
        print("   Run with --apply to repair")
    elif drift > 0 and args.apply:
        print(f"\n✅ DRIFT REPAIRED: {total_repaired} records written to Firestore")
    else:
        print(f"\n✅ No drift detected")

    return results


if __name__ == "__main__":
    asyncio.run(main())
