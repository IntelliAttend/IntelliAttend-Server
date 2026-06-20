import logging
import uuid
from datetime import datetime, timezone, timedelta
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
        student = await StudentService.get_by_roll_number(student_roll_number)
        if not student:
            raise HTTPException(
                status_code=404, detail=f"Student with roll number {student_roll_number} not found"
            )

        student_id = student["id"]

        existing_pass = await self.gate_pass_repo.get_active_pass_by_roll_number(
            student_roll_number
        )
        if existing_pass:
            pass

        token_id = str(uuid.uuid4())

        expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=ttl_minutes)
        token_payload = {
            "sub": student_id,
            "roll_number": student_roll_number,
            "token_id": token_id,
            "hod_id": hod_id,
            "type": "gate_pass",
        }

        token = create_access_token(
            data=token_payload, expires_delta=timedelta(minutes=ttl_minutes)
        )

        pass_data = {
            "student_id": student_id,
            "student_roll_number": student_roll_number,
            "student_name": student.get("name", "Unknown"),
            "hod_id": hod_id,
            "issued_at": datetime.now(timezone.utc),
            "expires_at": expires_at,
            "token_id": token_id,
            "status": GatePassStatus.ACTIVE,
        }

        pass_id = await self.gate_pass_repo.create(pass_data)
        pass_data["id"] = pass_id
        pass_data["token"] = token

        await NotificationService.send_gate_pass_notification(student_id, token, ttl_minutes)

        return pass_data

    async def verify_and_consume_token(
        self, watchman_id: str, gate_id: str, scanned_jwt: str
    ) -> Dict[str, Any]:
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

        if await self.blacklist_repo.is_blacklisted(token_id):
            raise HTTPException(status_code=403, detail="ALREADY USED")

        pass_doc = await self.gate_pass_repo.get_by_token_id(token_id)
        if not pass_doc:
            raise HTTPException(status_code=404, detail="Gate pass not found in records")

        if pass_doc["status"] != GatePassStatus.ACTIVE:
            raise HTTPException(status_code=403, detail=f"Pass status is {pass_doc['status']}")

        expiry = (
            datetime.fromtimestamp(payload["exp"]) if "exp" in payload else pass_doc["expires_at"]
        )
        if datetime.now(timezone.utc) > expiry:
            await self.gate_pass_repo.update(pass_doc["id"], {"status": GatePassStatus.EXPIRED})
            raise HTTPException(status_code=403, detail="EXPIRED")

        await self.blacklist_repo.blacklist_token(token_id, expiry)
        await self.gate_pass_repo.update(pass_doc["id"], {"status": GatePassStatus.CONSUMED})

        audit_data = {
            "student_id": student_id,
            "roll_number": roll_number,
            "gate_id": gate_id,
            "watchman_id": watchman_id,
            "exit_timestamp": datetime.now(timezone.utc),
            "sync_type": SyncType.ONLINE_LIVE,
        }
        await self.audit_repo.create(audit_data)

        await StudentService.update_campus_status(student_id, "OFF_CAMPUS", exit_time=datetime.now(timezone.utc))

        await websocket_manager.broadcast(
            {
                "event": "CAMPUS_HEATMAP_UPDATE",
                "data": {
                    "student_id": student_id,
                    "status": "OFF_CAMPUS",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                },
            }
        )

        return {"status": "SUCCESS", "student_id": student_id, "roll_number": roll_number}

    async def sync_offline_audits(self, watchman_id: str, logs: List[Dict[str, Any]]):
        results = {"processed": 0, "failed": 0, "errors": []}

        for log in logs:
            try:
                token_id = log.get("token_id")
                exit_ts = log.get("exit_timestamp")
                if isinstance(exit_ts, str):
                    exit_ts = datetime.fromisoformat(exit_ts.replace("Z", "+00:00"))

                pass_doc = await self.gate_pass_repo.get_by_token_id(token_id)
                expiry = pass_doc["expires_at"] if pass_doc else exit_ts + timedelta(hours=24)

                await self.blacklist_repo.blacklist_token(token_id, expiry)

                if pass_doc:
                    await self.gate_pass_repo.update(
                        pass_doc["id"], {"status": GatePassStatus.CONSUMED}
                    )

                audit_data = {
                    "student_id": log.get("student_id"),
                    "roll_number": log.get("roll_number"),
                    "gate_id": log.get("gate_id"),
                    "watchman_id": watchman_id,
                    "exit_timestamp": exit_ts,
                    "sync_type": SyncType.OFFLINE_SYNC,
                }
                await self.audit_repo.create(audit_data)

                await StudentService.update_campus_status(
                    log.get("student_id"), "OFF_CAMPUS", exit_time=exit_ts
                )

                results["processed"] += 1
            except Exception as e:
                logger.error(f"Error processing offline log for token {log.get('token_id')}: {e}")
                results["failed"] += 1
                results["errors"].append({"token_id": log.get("token_id"), "error": str(e)})

        if results["processed"] > 0:
            await websocket_manager.broadcast(
                {
                    "event": "CAMPUS_HEATMAP_UPDATE",
                    "data": {"count": results["processed"], "sync_type": "OFFLINE"},
                }
            )

        return results

    async def lookup_student_pass(self, roll_number: str) -> Dict[str, Any]:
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
        active_pass = await self.gate_pass_repo.get_active_pass_by_roll_number(roll_number)
        if not active_pass:
            raise HTTPException(
                status_code=400, detail="No active unexpired pass found for this roll number"
            )

        token_id = active_pass["token_id"]
        student_id = active_pass["student_id"]
        expiry = active_pass["expires_at"]

        await self.blacklist_repo.blacklist_token(token_id, expiry)
        await self.gate_pass_repo.update(active_pass["id"], {"status": GatePassStatus.CONSUMED})

        await self.audit_repo.create(
            {
                "student_id": student_id,
                "roll_number": roll_number,
                "gate_id": gate_id,
                "watchman_id": watchman_id,
                "exit_timestamp": datetime.now(timezone.utc),
                "sync_type": SyncType.ONLINE_LIVE,
            }
        )

        await StudentService.update_campus_status(student_id, "OFF_CAMPUS", exit_time=datetime.now(timezone.utc))

        await websocket_manager.broadcast(
            {
                "event": "CAMPUS_HEATMAP_UPDATE",
                "data": {"student_id": student_id, "status": "OFF_CAMPUS"},
            }
        )

        return {"status": "SUCCESS", "student_id": student_id}
