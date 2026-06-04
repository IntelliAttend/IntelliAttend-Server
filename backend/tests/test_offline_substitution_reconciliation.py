import asyncio

# Mock Firebase/Firestore before importing services
import sys
import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

sys.modules["app.core.firebase"] = MagicMock()

from app.services.session_service import SessionService


class TestOfflineReconciliation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session_service = SessionService()
        self.slot_id = "mon_0900_cse_a"
        self.date_str = "2026-04-16"
        self.room_id = "room_411"
        self.sub_id = "sub_professor@mrcet.ac.in"
        self.original_id = "original_prof@mrcet.ac.in"

    @patch("app.services.session_service.db")
    async def test_reconciliation_logic(self, mock_db):
        """
        Scenario:
        1. An offline ignition happened for a slot.
        2. There is a substitution override for that slot and date.
        3. The system should 'stitch' the session to the substitute.
        """
        # Mock Timetable Slot
        mock_slot = MagicMock()
        mock_slot.exists = True
        mock_slot.to_dict.return_value = {
            "classroom_id": self.room_id,
            "subject_id": "CS101",
            "section_id": "CSE_A",
            "faculty_emails": [self.original_id],
        }

        # Mock Substitution Override
        mock_override = MagicMock()
        mock_override.exists = True
        mock_override.to_dict.return_value = {"type": "SUBSTITUTION", "substitute_id": self.sub_id}

        # Setup mock db queries with AsyncMock for the get() call
        mock_db.collection.return_value.document.return_value.get = AsyncMock(
            side_effect=[
                mock_slot,  # First call in _resolve_offline_snapshot
                mock_override,  # Second call in _resolve_offline_snapshot
            ]
        )

        # Execute Reconciliation
        session = await self.session_service._resolve_offline_snapshot(self.slot_id, self.date_str)

        # Verify
        self.assertIsNotNone(session)
        self.assertEqual(session["faculty_id"], self.sub_id)
        self.assertEqual(session["id"], self.slot_id)
        self.assertTrue(session["is_synthesized"])

    @patch("app.services.session_service.db")
    async def test_fallback_to_original_faculty(self, mock_db):
        """
        Scenario: Offline ignition, but NO substitution exists.
        Result: Should fall back to the original faculty from the timetable.
        """
        mock_slot = MagicMock()
        mock_slot.exists = True
        mock_slot.to_dict.return_value = {
            "classroom_id": self.room_id,
            "subject_id": "CS101",
            "section_id": "CSE_A",
            "faculty_emails": [self.original_id],
        }

        mock_override_none = MagicMock()
        mock_override_none.exists = False

        mock_db.collection.return_value.document.return_value.get = AsyncMock(
            side_effect=[
                mock_slot,
                mock_override_none,
                mock_override_none,
            ]
        )

        session = await self.session_service._resolve_offline_snapshot(self.slot_id, self.date_str)

        self.assertIsNotNone(session)
        self.assertEqual(session["faculty_id"], self.original_id)


if __name__ == "__main__":
    unittest.main()
