import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List

from fastapi import HTTPException

from app.core.security import create_access_token, decode_token
from app.modules.gatepass.repository import (
    BoundaryAuditRepository,
    GatePassRepository,
    TokenBlacklistRepository,
)
from app.modules.gatepass.schemas import GatePassStatus, SyncType
from app.services.notification_service import NotificationService
from app.services.student_service import StudentService
from app.services.system.websocket_manager import manager as websocket_manager

logger = logging.getLogger(__name__)


class GatePassService:
    def __init__(self):
        self.gate_pass_repo = GatePassRepository()
        self.audit_repo = BoundaryAuditRepository()
        self.blacklist_repo = TokenBlacklistRepository()

    async def issue_gate_pass(
        self, hod_id: str, student_roll_number: str, ttl_minutes: int
    ) -> Dict[str, Any]:
        """Issue a new gate pass for a student."""
        # 1. Fetch student
        student = await StudentService.get_by_roll_number(student_roll_number)
        if not student:
            raise HTTPException(
                status_code=404, detail=f"Student with roll number {student_roll_number} not found"
            )

        student_id = student["id"]

        # 2. Check for existing active pass
        existing_pass = await self.gate_pass_repo.get_active_pass_by_roll_number(
            student_roll_number
        )
        if existing_pass:
            # Optionally invalidate previous pass or just return it?
            # Requirements say "Issue Pass", let's issue a new one and mark old as expired if needed.
            # For simplicity, let's just allow issuing a new one.
            pass

        # 3. Generate unique Token_ID
        token_id = str(uuid.uuid4())

        # 4. Create JWT
        expires_at = datetime.utcnow() + timedelta(minutes=ttl_minutes)
        token_payload = {
            "sub": student_id,
            "roll_number": student_roll_number,
            "token_id": token_id,
            "hod_id": hod_id,
            "type": "gate_pass",
        }

        # We use a custom expiry for the gate pass JWT
        token = create_access_token(
            data=token_payload, expires_delta=timedelta(minutes=ttl_minutes)
        )

        # 5. Store in Firestore
        pass_data = {
            "student_id": student_id,
            "student_roll_number": student_roll_number,
            "student_name": student.get("name", "Unknown"),
            "hod_id": hod_id,
            "issued_at": datetime.utcnow(),
            "expires_at": expires_at,
            "token_id": token_id,
            "status": GatePassStatus.ACTIVE,
        }

        pass_id = await self.gate_pass_repo.create(pass_data)
        pass_data["id"] = pass_id
        pass_data["token"] = token

        # 6. Send FCM Notification
        await NotificationService.send_gate_pass_notification(student_id, token, ttl_minutes)

        return pass_data

    async def verify_and_consume_token(
        self, watchman_id: str, gate_id: str, scanned_jwt: str
    ) -> Dict[str, Any]:
        """Verify a scanned JWT, check blacklist, and consume it."""
        try:
            payload = decode_token(scanned_jwt)
        except HTTPException as e:
            raise e
        except Exception as e:
            raise HTTPException(status_code=401, detail="Invalid token")

        if payload.get("type") != "gate_pass":
            raise HTTPException(status_code=400, detail="Not a gate pass token")

        token_id = payload.get("token_id")
        student_id = payload.get("sub")
        roll_number = payload.get("roll_number")

        if not token_id or not student_id:
            raise HTTPException(status_code=400, detail="Invalid token payload")

        # 1. Check Blacklist
        if await self.blacklist_repo.is_blacklisted(token_id):
            raise HTTPException(status_code=403, detail="ALREADY USED")

        # 2. Check DB status and expiry (redundant but safe)
        pass_doc = await self.gate_pass_repo.get_by_token_id(token_id)
        if not pass_doc:
            # Might be valid JWT but not in our DB? (Shouldn't happen)
            raise HTTPException(status_code=404, detail="Gate pass not found in records")

        if pass_doc["status"] != GatePassStatus.ACTIVE:
            raise HTTPException(status_code=403, detail=f"Pass status is {pass_doc['status']}")

        expiry = (
            datetime.fromtimestamp(payload["exp"]) if "exp" in payload else pass_doc["expires_at"]
        )
        if datetime.utcnow() > expiry:
            # Mark as expired in DB if not already
            await self.gate_pass_repo.update(pass_doc["id"], {"status": GatePassStatus.EXPIRED})
            raise HTTPException(status_code=403, detail="EXPIRED")

        # 3. Consume Token Atomically (conceptually)
        # Add to Blacklist
        await self.blacklist_repo.blacklist_token(token_id, expiry)

        # Update Gate Pass status
        await self.gate_pass_repo.update(pass_doc["id"], {"status": GatePassStatus.CONSUMED})

        # 4. Log Audit
        audit_data = {
            "student_id": student_id,
            "roll_number": roll_number,
            "gate_id": gate_id,
            "watchman_id": watchman_id,
            "exit_timestamp": datetime.utcnow(),
            "sync_type": SyncType.ONLINE_LIVE,
        }
        await self.audit_repo.create(audit_data)

        # 5. Update Student Status
        # We need a student status field, let's assume 'campus_status'
        await StudentService.db.collection("students").document(student_id).update(
            {"campus_status": "OFF_CAMPUS", "last_exit_at": datetime.utcnow()}
        )

        # 6. Emit WebSocket Event
        await websocket_manager.broadcast(
            {
                "event": "CAMPUS_HEATMAP_UPDATE",
                "data": {
                    "student_id": student_id,
                    "status": "OFF_CAMPUS",
                    "timestamp": datetime.utcnow().isoformat(),
                },
            }
        )

        return {"status": "SUCCESS", "student_id": student_id, "roll_number": roll_number}

    async def sync_offline_audits(self, watchman_id: str, logs: List[Dict[str, Any]]):
        """Process batch of offline logs."""
        results = {"processed": 0, "failed": 0, "errors": []}

        for log in logs:
            try:
                token_id = log.get("token_id")
                # Even if offline, we should blacklist these tokens once synced
                # and update student status.

                # We trust the timestamp from the device for offline sync
                exit_ts = log.get("exit_timestamp")
                if isinstance(exit_ts, str):
                    exit_ts = datetime.fromisoformat(exit_ts.replace("Z", "+00:00"))

                # 1. Blacklist token (assume it expires 24h from exit if unknown, or fetch from DB)
                pass_doc = await self.gate_pass_repo.get_by_token_id(token_id)
                expiry = pass_doc["expires_at"] if pass_doc else exit_ts + timedelta(hours=24)

                await self.blacklist_repo.blacklist_token(token_id, expiry)

                if pass_doc:
                    await self.gate_pass_repo.update(
                        pass_doc["id"], {"status": GatePassStatus.CONSUMED}
                    )

                # 2. Create Audit Log
                audit_data = {
                    "student_id": log.get("student_id"),
                    "roll_number": log.get("roll_number"),
                    "gate_id": log.get("gate_id"),
                    "watchman_id": watchman_id,
                    "exit_timestamp": exit_ts,
                    "sync_type": SyncType.OFFLINE_SYNC,
                }
                await self.audit_repo.create(audit_data)

                # 3. Update Student Status (Latest one wins if multiple)
                await StudentService.db.collection("students").document(
                    log.get("student_id")
                ).update({"campus_status": "OFF_CAMPUS", "last_exit_at": exit_ts})

                results["processed"] += 1
            except Exception as e:
                logger.error(f"Error processing offline log for token {log.get('token_id')}: {e}")
                results["failed"] += 1
                results["errors"].append({"token_id": log.get("token_id"), "error": str(e)})

        # Final heatmap update
        if results["processed"] > 0:
            await websocket_manager.broadcast(
                {
                    "event": "CAMPUS_HEATMAP_UPDATE",
                    "data": {"count": results["processed"], "sync_type": "OFFLINE"},
                }
            )

        return results

    async def lookup_student_pass(self, roll_number: str) -> Dict[str, Any]:
        """Lookup student and their active pass."""
        student = await StudentService.get_by_roll_number(roll_number)
        if not student:
            raise HTTPException(status_code=404, detail="Student not found")

        active_pass = await self.gate_pass_repo.get_active_pass_by_roll_number(roll_number)

        return {
            "student_id": student["id"],
            "student_name": student.get("name"),
            "student_photo_url": student.get("profile_pic_url"),
            "roll_number": student.get("roll_number"),
            "active_pass": active_pass,
        }

    async def manual_exit(self, watchman_id: str, gate_id: str, roll_number: str):
        """Manually execute an exit for a student."""
        active_pass = await self.gate_pass_repo.get_active_pass_by_roll_number(roll_number)
        if not active_pass:
            raise HTTPException(
                status_code=400, detail="No active unexpired pass found for this roll number"
            )

        token_id = active_pass["token_id"]
        student_id = active_pass["student_id"]
        expiry = active_pass["expires_at"]

        # Consume it
        await self.blacklist_repo.blacklist_token(token_id, expiry)
        await self.gate_pass_repo.update(active_pass["id"], {"status": GatePassStatus.CONSUMED})

        # Log Audit
        await self.audit_repo.create(
            {
                "student_id": student_id,
                "roll_number": roll_number,
                "gate_id": gate_id,
                "watchman_id": watchman_id,
                "exit_timestamp": datetime.utcnow(),
                "sync_type": SyncType.ONLINE_LIVE,
            }
        )

        # Update Status
        await StudentService.db.collection("students").document(student_id).update(
            {"campus_status": "OFF_CAMPUS", "last_exit_at": datetime.utcnow()}
        )

        # WebSocket
        await websocket_manager.broadcast(
            {
                "event": "CAMPUS_HEATMAP_UPDATE",
                "data": {"student_id": student_id, "status": "OFF_CAMPUS"},
            }
        )

        return {"status": "SUCCESS", "student_id": student_id}
