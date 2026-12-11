"""Pure timetable helpers used by board hydration and substitution."""

from app.services.board.board_hydration_service import BoardHydrationService


def test_break_slot_is_inserted_between_matching_periods():
    schedule = {
        "monday": [
            {"slot_id": "a", "end_time": "09:50"},
            {"slot_id": "b", "start_time": "10:00"},
        ]
    }
    breaks = [
        {
            "id": "B1",
            "start": "09:50",
            "end": "10:00",
            "period_number": 0,
            "period_name": "Break",
        }
    ]
    result = BoardHydrationService._insert_break_slots(schedule, breaks)
    assert [row["slot_id"] for row in result["monday"]] == ["a", "break-B1", "b"]


def test_no_break_is_inserted_when_periods_are_contiguous():
    schedule = {
        "monday": [
            {"slot_id": "a", "end_time": "09:50"},
            {"slot_id": "b", "start_time": "09:50"},
        ]
    }
    result = BoardHydrationService._insert_break_slots(
        schedule,
        [{"id": "B1", "start": "10:30", "end": "10:45"}],
    )
    assert [row["slot_id"] for row in result["monday"]] == ["a", "b"]
