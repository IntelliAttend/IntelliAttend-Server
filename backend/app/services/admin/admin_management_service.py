"""
Admin Management Service - Handles creation and management of Admin/Super Admin users
"""

import logging
import secrets
from datetime import datetime, timedelta
from typing import Any

from firebase_admin import auth
from google.cloud import firestore
from google.cloud.firestore import FieldFilter

from app.core.firebase import db
from app.core.security import get_password_hash
from app.schemas.super_admin_schema import AdminUserCreate
from app.services.monitoring.audit_service import AuditService

logger = logging.getLogger(__name__)


class AdminManagementService:
    """Service for managing administrative accounts"""

    COLLECTION_USERS = "users"

    @staticmethod
    async def create_admin_user(data: AdminUserCreate, actor_id: str) -> str:
        """
        Create a new Admin or Super Admin user with hashed password.

        Args:
            data (AdminUserCreate): Admin user details
            actor_id (str): UID of the person performing the action

        Returns:
            str: The ID of the created user
        """
        # Check if user already exists
        user_ref = db.collection(AdminManagementService.COLLECTION_USERS).document(data.id)
        doc = await user_ref.get()
        if doc.exists:
            raise ValueError(f"User with ID {data.id} already exists")

        user_dict = {
            "id": data.id,
            "email": data.email,
            "name": data.name,
            "role": data.role.lower(),
            "password_hash": get_password_hash(data.password),
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
            "status": "ACTIVE",
        }

        # Save to Firestore
        await user_ref.set(user_dict)

        # Log the action
        await AuditService.log_action(
            actor_id=actor_id,
            action_type="CREATE",
            resource="USER",
            resource_id=data.id,
            details={"role": data.role, "email": data.email},
        )

        logger.info(f"Admin user created: {data.id} with role {data.role} by {actor_id}")
        return data.id

    @staticmethod
    async def list_admins() -> list[dict[str, Any]]:
        """List all administrative users"""
        query = db.collection(AdminManagementService.COLLECTION_USERS).where(
            filter=FieldFilter("role", "in", ["admin", "super_admin"])
        )
        docs = query.stream()

        admins = []
        async for doc in docs:
            admin_data = doc.to_dict()
            # Remove sensitive data
            if "password_hash" in admin_data:
                del admin_data["password_hash"]
            admins.append(admin_data)

        return admins

    @staticmethod
    async def recover_username(email: str) -> bool:
        """
        Recover admin ID by email.
        In production, this would send an email.
        """
        query = (
            db.collection(AdminManagementService.COLLECTION_USERS)
            .where(filter=FieldFilter("email", "==", email))
            .where(filter=FieldFilter("role", "in", ["admin", "super_admin"]))
        )
        docs = query.stream()

        found = False
        async for doc in docs:
            user_data = doc.to_dict()
            # In production: send_email(email, "Your Admin ID", f"Your ID is: {user_data['id']}")
            logger.info(f"USERNAME_RECOVERY: Email sent to {email} containing ID {user_data['id']}")
            found = True

        return found

    @staticmethod
    async def initiate_password_reset(admin_id: str, email: str) -> str | None:
        """
        Initiate password reset by generating a token.
        """
        user_ref = db.collection(AdminManagementService.COLLECTION_USERS).document(admin_id)
        doc = await user_ref.get()

        if not doc.exists:
            return None

        user_data = doc.to_dict()
        if user_data.get("email") != email:
            return None

        # Generate secure token
        token = secrets.token_urlsafe(32)
        expiry = datetime.utcnow() + timedelta(hours=1)

        # Store token in a separate collection "password_resets"
        reset_data = {"admin_id": admin_id, "token": token, "expiry": expiry, "used": False}

        await db.collection("password_resets").document(token).set(reset_data)

        # In production: send_email(email, "Password Reset", f"Your token is: {token}")
        logger.info(f"PASSWORD_RESET_INITIATED: Token generated for {admin_id}: {token}")

        return token

    @staticmethod
    async def complete_password_reset(token: str, new_password: str) -> bool:
        """
        Complete password reset using a valid token.

        If the user has been migrated to Firebase Auth, the password is updated
        there directly and the Firestore hash is deleted.
        """
        reset_ref = db.collection("password_resets").document(token)
        doc = await reset_ref.get()

        if not doc.exists:
            return False

        reset_data = doc.to_dict()
        if reset_data.get("used") or reset_data.get("expiry") < datetime.utcnow():
            return False

        admin_id = reset_data["admin_id"]

        # Check if user has been migrated to Firebase Auth
        user_ref = db.collection(AdminManagementService.COLLECTION_USERS).document(admin_id)
        user_doc = await user_ref.get()
        user_data = user_doc.to_dict() if user_doc.exists else {}
        firebase_uid = user_data.get("firebase_uid")

        if firebase_uid:
            # Firebase Auth is the source of truth
            try:
                auth.update_user(firebase_uid, password=new_password)
                await user_ref.update(
                    {
                        "password_hash": firestore.DELETE_FIELD,
                        "updated_at": firestore.SERVER_TIMESTAMP,
                    }
                )
            except Exception as e:
                logger.error(f"Firebase password update failed for {admin_id}: {e}")
                return False
        else:
            # Legacy path — update Firestore hash
            await user_ref.update(
                {
                    "password_hash": get_password_hash(new_password),
                    "updated_at": firestore.SERVER_TIMESTAMP,
                }
            )

        # Mark token as used
        await reset_ref.update({"used": True})

        # Log action
        await AuditService.log_action(
            actor_id=admin_id,
            action_type="UPDATE",
            resource="USER",
            resource_id=admin_id,
            details={"action": "password_reset", "firebase_uid": firebase_uid},
        )

        logger.info(f"PASSWORD_RESET_COMPLETED: User {admin_id} reset their password (firebase_uid={firebase_uid}).")
        return True
