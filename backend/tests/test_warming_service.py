"""Unit tests for WarmingService — cache warming + session lifecycle."""

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.monitoring.warming_service import WarmingService


@pytest.fixture(autouse=True)
def reset_hydration_guard():
    """Reset the class-level hydration guard between tests."""
    WarmingService._hydration_in_progress = False
    yield


@pytest.fixture
def mock_redis():
    with patch("app.core.redis.redis_client") as m:
        m.get = AsyncMock()
        m.set = AsyncMock()
        yield m


@pytest.fixture
def mock_slot_defs():
    definitions = {
        "slots": [
            {"id": "S1", "start": "08:00", "end": "09:00", "label": "Hour 1", "isBreak": False},
            {"id": "S2", "start": "09:00", "end": "10:00", "label": "Hour 2", "isBreak": False},
            {"id": "B1", "start": "10:00", "end": "10:15", "label": "Break", "isBreak": True},
        ]
    }
    with patch("app.services.academic.slot_definition_service.SlotDefinitionService.get_definitions",
               new_callable=AsyncMock, return_value=definitions), \
         patch("app.services.academic.slot_definition_service.SlotDefinitionService.resolve_slot",
               side_effect=lambda sid, defs: next(
                   (s for s in defs["slots"] if s["id"] == sid), None
               )), \
         patch("app.services.academic.slot_definition_service.SlotDefinitionService._to_minutes",
               side_effect=lambda t: int(t.split(":")[0]) * 60 + int(t.split(":")[1])):
        yield


class TestGetCachedTimeRangeAssignments:
    """Tests for WarmingService._get_cached_time_range_assignments."""

    @pytest.mark.asyncio
    async def test_no_redis_returns_none(self):
        with patch("app.core.redis.redis_client", None):
            result = await WarmingService._get_cached_time_range_assignments(
                "Monday", "08:00", "09:00",
            )
        assert result is None

    @pytest.mark.asyncio
    async def test_empty_cache_returns_none(self, mock_redis, mock_slot_defs):
        mock_redis.get.return_value = None
        result = await WarmingService._get_cached_time_range_assignments(
            "Monday", "08:00", "09:00",
        )
        assert result is None
        mock_redis.get.assert_called_once_with("warming:today_assignments:Monday")

    @pytest.mark.asyncio
    async def test_no_definitions_returns_none(self, mock_redis):
        mock_redis.get.return_value = json.dumps([{"slot_id": "S1"}])
        with patch(
            "app.services.academic.slot_definition_service.SlotDefinitionService.get_definitions",
            new_callable=AsyncMock, return_value=None,
        ):
            result = await WarmingService._get_cached_time_range_assignments(
                "Monday", "08:00", "09:00",
            )
        assert result is None

    @pytest.mark.asyncio
    async def test_filters_by_time_window(self, mock_redis, mock_slot_defs):
        assignments = [
            {"slot_id": "S1", "section_id": "sec1"},
            {"slot_id": "S2", "section_id": "sec2"},
        ]
        mock_redis.get.return_value = json.dumps(assignments)

        result = await WarmingService._get_cached_time_range_assignments(
            "Monday", "08:30", "09:30",
        )
        assert result is not None
        assert len(result) == 2
        assert result[0]["section_id"] == "sec1"
        assert result[0]["start_time"] == "08:00"
        assert result[0]["end_time"] == "09:00"
        assert result[1]["section_id"] == "sec2"
        assert result[1]["start_time"] == "09:00"
        assert result[1]["end_time"] == "10:00"

    @pytest.mark.asyncio
    async def test_skip_break_slots(self, mock_redis, mock_slot_defs):
        assignments = [
            {"slot_id": "B1", "section_id": "sec_break"},
            {"slot_id": "S1", "section_id": "sec1"},
        ]
        mock_redis.get.return_value = json.dumps(assignments)

        result = await WarmingService._get_cached_time_range_assignments(
            "Monday", "08:00", "10:30",
        )
        assert result is not None
        assert len(result) == 1
        assert result[0]["section_id"] == "sec1"

    @pytest.mark.asyncio
    async def test_corrupted_cache_returns_none(self, mock_redis):
        mock_redis.get.return_value = "not valid json"
        result = await WarmingService._get_cached_time_range_assignments(
            "Monday", "08:00", "09:00",
        )
        assert result is None

    @pytest.mark.asyncio
    async def test_no_overlap_returns_empty(self, mock_redis, mock_slot_defs):
        assignments = [{"slot_id": "S1", "section_id": "sec1"}]
        mock_redis.get.return_value = json.dumps(assignments)

        result = await WarmingService._get_cached_time_range_assignments(
            "Monday", "11:00", "12:00",
        )
        assert result is not None
        assert len(result) == 0

    @pytest.mark.asyncio
    async def test_exact_boundary_start(self, mock_redis, mock_slot_defs):
        assignments = [{"slot_id": "S1", "section_id": "sec1"}]
        mock_redis.get.return_value = json.dumps(assignments)

        result = await WarmingService._get_cached_time_range_assignments(
            "Monday", "08:00", "09:00",
        )
        assert result is not None
        assert len(result) == 1
        assert result[0]["section_id"] == "sec1"

    @pytest.mark.asyncio
    async def test_exact_boundary_end(self, mock_redis, mock_slot_defs):
        assignments = [{"slot_id": "S1", "section_id": "sec1"}]
        mock_redis.get.return_value = json.dumps(assignments)

        result = await WarmingService._get_cached_time_range_assignments(
            "Monday", "09:00", "10:00",
        )
        assert result is not None
        assert len(result) == 0

    @pytest.mark.asyncio
    async def test_redis_exception_returns_none(self, mock_redis):
        mock_redis.get.side_effect = Exception("Connection refused")
        result = await WarmingService._get_cached_time_range_assignments(
            "Monday", "08:00", "09:00",
        )
        assert result is None


class TestAutoTerminateExpiredSessions:
    """Tests for WarmingService._auto_terminate_expired_sessions."""

    @pytest.fixture
    def mock_now(self):
        return datetime(2026, 5, 22, 9, 30, 0, tzinfo=UTC)

    def _make_mock_session_doc(self, exists=True, status="active"):
        doc = MagicMock()
        doc.exists = exists
        if exists:
            doc.to_dict.return_value = {"status": status}
        return doc

    @pytest.mark.asyncio
    async def test_cache_hit_terminates_expired(self, mock_redis, mock_slot_defs, mock_now):
        slot_end_past_grace = "09:30"
        cached = [
            {"slot_id": "S1", "section_id": "sec1", "id": "assign1",
             "end_time": slot_end_past_grace},
        ]
        mock_redis.get.return_value = json.dumps(cached)
        mock_redis.hget = AsyncMock(return_value=b"active")

        with patch("app.core.session_id.generate_deterministic_session_id",
                   return_value="session_s1") as mock_gen, \
             patch("app.core.firebase.db") as mock_db, \
             patch("app.services.auth.active_sessions_service.ActiveSessionsService."
                   "end_active_session", new_callable=AsyncMock) as mock_end:

            await WarmingService._auto_terminate_expired_sessions(mock_now)

            mock_gen.assert_called_once_with(slot_id="assign1")
            mock_end.assert_called_once_with("session_s1")

    @pytest.mark.asyncio
    async def test_cache_hit_skips_within_grace(self, mock_redis, mock_slot_defs, mock_now):
        recent_end = "09:55"
        cached = [
            {"slot_id": "S1", "section_id": "sec1", "id": "assign1",
             "end_time": recent_end},
        ]
        mock_redis.get.return_value = json.dumps(cached)

        with patch("app.services.auth.active_sessions_service.ActiveSessionsService."
                   "end_active_session", new_callable=AsyncMock) as mock_end:
            await WarmingService._auto_terminate_expired_sessions(mock_now)
            mock_end.assert_not_called()

    @pytest.mark.asyncio
    async def test_cache_hit_skips_break(self, mock_redis, mock_slot_defs, mock_now):
        cached = [
            {"slot_id": "B1", "section_id": "sec_break", "id": "assign_break",
             "end_time": "09:00", "_is_break": True},
        ]
        mock_redis.get.return_value = json.dumps(cached)

        with patch("app.services.auth.active_sessions_service.ActiveSessionsService."
                   "end_active_session", new_callable=AsyncMock) as mock_end:
            await WarmingService._auto_terminate_expired_sessions(mock_now)
            mock_end.assert_not_called()

    @pytest.mark.asyncio
    async def test_cache_hit_skips_already_ended(self, mock_redis, mock_slot_defs, mock_now):
        cached = [
            {"slot_id": "S1", "section_id": "sec1", "id": "assign1",
             "end_time": "09:00"},
        ]
        mock_redis.get.return_value = json.dumps(cached)

        with patch("app.core.firebase.db") as mock_db, \
             patch("app.services.auth.active_sessions_service.ActiveSessionsService."
                   "end_active_session", new_callable=AsyncMock) as mock_end:

            mock_db.collection.return_value.document.return_value.get = AsyncMock(
                return_value=self._make_mock_session_doc(exists=True, status="ended"),
            )

            await WarmingService._auto_terminate_expired_sessions(mock_now)
            mock_end.assert_not_called()

    @pytest.mark.asyncio
    async def test_cache_miss_returns_early(self, mock_redis, mock_slot_defs, mock_now):
        mock_redis.get.return_value = None

        with patch(
            "app.services.auth.active_sessions_service.ActiveSessionsService."
            "end_active_session", new_callable=AsyncMock,
        ) as mock_end:
            await WarmingService._auto_terminate_expired_sessions(mock_now)
            mock_end.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_assignments_skips(self, mock_redis, mock_slot_defs, mock_now):
        mock_redis.get.return_value = None

        with patch(
            "app.services.academic.timetable_assignment_service.TimetableAssignmentService.get_by_time_range",
            new_callable=AsyncMock, return_value=[],
        ), patch("app.core.firebase.db") as mock_db:
            mock_db.collection.return_value.where.return_value.stream.__aiter__.return_value = iter([])

            with patch("app.services.auth.active_sessions_service.ActiveSessionsService."
                       "end_active_session", new_callable=AsyncMock) as mock_end:
                await WarmingService._auto_terminate_expired_sessions(mock_now)
                mock_end.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_redis_returns_early(self, mock_slot_defs, mock_now):
        with patch("app.core.redis.redis_client", None):

            with patch("app.services.auth.active_sessions_service.ActiveSessionsService."
                       "end_active_session", new_callable=AsyncMock) as mock_end:
                await WarmingService._auto_terminate_expired_sessions(mock_now)
                mock_end.assert_not_called()


class TestSentinelKeyGuard:
    """Tests for the date-stamped sentinel key guard in execute_golden_hour_hydration."""

    @pytest.fixture
    def mock_redis_sentinel(self):
        with patch("app.core.redis.redis_client") as m:
            m.exists = AsyncMock()
            m.set = AsyncMock()
            m.setex = AsyncMock()
            yield m

    @pytest.mark.asyncio
    async def test_sentinel_exists_skips_firestore(self, mock_redis_sentinel):
        """Sentinel present + force_run=False → skip hydration entirely."""
        mock_redis_sentinel.exists.return_value = True

        with patch.object(WarmingService, "_execute_hydration_once", new_callable=AsyncMock) as mock_hydrate:
            await WarmingService.execute_golden_hour_hydration(force_run=False)
            mock_hydrate.assert_not_called()

    @pytest.mark.asyncio
    async def test_sentinel_missing_proceeds(self, mock_redis_sentinel):
        """Sentinel absent + force_run=False → call _execute_hydration_once."""
        mock_redis_sentinel.exists.return_value = False

        with patch.object(WarmingService, "_execute_hydration_once", new_callable=AsyncMock) as mock_hydrate:
            await WarmingService.execute_golden_hour_hydration(force_run=False)
            mock_hydrate.assert_called_once()

    @pytest.mark.asyncio
    async def test_force_run_bypasses_sentinel(self, mock_redis_sentinel):
        """force_run=True bypasses sentinel guard even when key exists."""
        mock_redis_sentinel.exists.return_value = True

        with patch.object(WarmingService, "_execute_hydration_once", new_callable=AsyncMock) as mock_hydrate:
            await WarmingService.execute_golden_hour_hydration(force_run=True)
            mock_hydrate.assert_called_once()

    @pytest.mark.asyncio
    async def test_sentinel_written_after_successful_hydration(self, mock_redis_sentinel):
        """_execute_hydration_once writes sentinel key with 28h TTL (100800s)."""
        mock_redis_sentinel.exists.return_value = False

        with patch(
            "app.services.academic.timetable_assignment_service.TimetableAssignmentService.find",
            new_callable=AsyncMock,
            return_value=[{"faculty_id": "f1", "day_of_week": "Monday"}],
        ), patch.object(WarmingService, "populate_redis_distinct_lookups", new_callable=AsyncMock):
            await WarmingService._execute_hydration_once()

            mock_redis_sentinel.setex.assert_called_once()
            call_args = mock_redis_sentinel.setex.call_args[0]
            assert call_args[0].startswith("system:status:hydrated:")
            assert call_args[1] == 100800
            assert call_args[2] == "true"
