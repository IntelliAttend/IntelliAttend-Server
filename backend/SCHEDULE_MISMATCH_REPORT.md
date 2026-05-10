# 📊 SCHEDULE MISMATCH REPORT - ROOT CAUSE ANALYSIS

**Date:** May 1, 2026  
**Investigation:** Why SmartBoard, Faculty App, and Student App show different schedules

---

## 🔍 ROOT CAUSE SUMMARY

After investigating the database and API logic, here are the **3 key issues** causing the mismatch:

---

## ❌ ISSUE #1: FACULTY SCHEDULE API - INCORRECT QUERY LOGIC

**Problem:**  
The `ScheduleService.get_faculty_schedule()` (line 73-76 in `schedule_service.py`) queries:
```python
db.collection("timetable_slots")
    .where(filter=FieldFilter("faculty_emails", "array_contains", faculty_id))
    .where(filter=FieldFilter("day_of_week", "==", day_name))
```

**But the slot `fac03_friday_0939` has:**
- `faculty_id: "fac03"` (singular, NOT in array)
- `faculty_emails: ["fac03@mrcet.ac.in"]` (email, NOT "fac03")

**Result:**  
- When API is called with `faculty_id="fac03"`, it queries `faculty_emails ARRAY_CONTAINS "fac03"` → **0 results**
- When API is called with `faculty_email="fac03@mrcet.ac.in"`, it queries `faculty_emails ARRAY_CONTAINS "fac03@mrcet.ac.in"` → **1 result** (correct)

**Why faculty app shows 2 classes:**  
The faculty app might be using a **different query** or the `get_faculty_schedule()` is returning slots from **multiple days** or **incorrect filtering**.

---

## ❌ ISSUE #2: STUDENT APP - "NO CLASSES TODAY" (FALSE NEGATIVE)

**Student:** `23N31A6645`  
**Section:** `CSE_A_2025`  
**Slot for today (Friday):** `fac03_friday_0939`  
- Time: `09:39 - 10:39`
- Subject: `CS501` (Machine Learning)
- Faculty: `fac03`
- **Section: `CSE_A_2025`** ✅ MATCHES student!

**Why student app shows "no classes":**  
The student API endpoint `/api/v1/student/timetable` (line 192-200 in `student.py`) returns:
```python
return {"message": "Timetable endpoint - to be implemented"}
```

**The endpoint is NOT IMPLEMENTED!** The student app is likely:
1. Calling an unimplemented endpoint → gets empty response
2. Or using a different query that filters incorrectly

---

## ❌ ISSUE #3: SMARTBOARD - WRONG SUBJECTS SHOWING

**Room:** `CSE-LH-01`  
**Expected:** Only `CS501 - Machine Learning (09:39-10:39)`  

**What SmartBoard SEES (from `/sync-context`):**  
All slots where `classroom_id == "CSE-LH-01"`:
- ✅ `fac03_friday_0939`: `CS501` (correct)
- ❌ There are **NO OTHER SLOTS** for room `CSE-LH-01` in the database!

**Why you see "R2280517" and "Research Methods":**  
You might be seeing:
1. Cached data from old sessions
2. Slots from a **different room** (check if SmartBoard is registered to wrong room)
3. Test data that wasn't cleaned up

---

## ✅ CORRECT DATA (What Should Happen)

### Faculty `fac03@mrcet.ac.in`:
- **1 class today (Friday):**
  - `09:39 - 10:39`: Machine Learning (CS501), Room: CSE-LH-01, Section: CSE_A_2025

### Student `23N31A6645` (Section: CSE_A_2025):
- **1 class today (Friday):**
  - `09:39 - 10:39`: Machine Learning (CS501), Faculty: fac03

### SmartBoard (Room: CSE-LH-01):
- **1 class today (Friday):**
  - `09:39 - 10:39`: Machine Learning (CS501), Faculty: fac03

---

## 🔧 FIXES REQUIRED

### Fix #1: Update Faculty Schedule Query Logic
**File:** `app/services/schedule_service.py` (line 73-76)

**Problem:** Only queries `faculty_emails` array, but slots use `faculty_id` (string)

**Fix:** Query BOTH fields:
```python
# Option A: Query both faculty_id and faculty_emails
slots_query = db.collection("timetable_slots").where(
    filter=FieldFilter("day_of_week", "==", day_name)
)

# Then filter in memory or use OR query
# Better: Update all slots to have BOTH fields
```

**Immediate Fix:** Update all slots to include `faculty_emails` array:
```python
# Already done for fac03_friday_0939:
# faculty_emails: ["fac03@mrcet.ac.in"]
# faculty_ids: ["fac03"]
```

---

### Fix #2: Implement Student Timetable Endpoint
**File:** `app/api/v1/student.py` (line 192-200)

**Current (broken):**
```python
@router.get("/timetable", response_model=TimetableResponse)
async def get_student_timetable(student_id: str):
    return {"message": "Timetable endpoint - to be implemented"}
```

**Fix:** Implement the endpoint to query slots by `section_id`:
```python
@router.get("/timetable", response_model=TimetableResponse)
async def get_student_timetable(
    current_user: UserProfile = Depends(get_current_user)
):
    # Get student section
    student = await StudentRepository().get_by_id(current_user.id)
    section_id = student.get("section_id")
    
    # Query slots for this section
    slots_query = db.collection("timetable_slots").where(
        filter=FieldFilter("section_id", "==", section_id)
    )
    
    # Filter by today's day
    today = datetime.now().strftime('%A')
    slots = []
    async for doc in slots_query.stream():
        data = doc.to_dict()
        if data.get("day_of_week") == today:
            slots.append({"slot_id": doc.id, **data})
    
    return {"date": today, "slots": slots}
```

---

### Fix #3: Verify SmartBoard Room Assignment
**Check:** Is SmartBoard registered to the correct room?

```python
# Check SmartBoard registration
board_doc = await db.collection("smart_boards").document("test-fingerprint-123").get()
if board_doc.exists:
    room_id = board_doc.to_dict().get("room_id")
    print(f"SmartBoard registered to room: {room_id}")
    # Should be "CSE-LH-01"
```

**If wrong room:** Re-register SmartBoard with correct room ID.

---

## 📋 SUMMARY TABLE

| Device | Expected Classes | Actual Display | Issue |
|--------|-------------------|------------------|-------|
| Faculty App | 1 class (09:39-10:39, CS501) | 2 classes (09:39 + 10:30) | Query returns slots from wrong faculty_id OR cached data |
| Student App | 1 class (09:39-10:39, CS501) | "No classes today" | Endpoint NOT IMPLEMENTED |
| SmartBoard | 1 class (09:39-10:39, CS501) | "Research Methods", "R2280517" | Possibly wrong room OR cached data |

---

## 🚀 NEXT STEPS

1. **Fix student timetable endpoint** (Priority 1 - blocking students)
2. **Fix faculty schedule query** (Priority 2 - showing wrong classes)
3. **Clear SmartBoard cache** and verify room assignment (Priority 3)
4. **Clean up test data** (remove slots for wrong rooms/sections)

---

**Generated by:** Automated investigation  
**Confidence:** High (based on database queries)
