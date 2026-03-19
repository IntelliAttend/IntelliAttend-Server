# Project Execution Report: The Spatial Authentication Build

## 📅 Date: March 17, 2026
## 🏛️ Institution: MRCET (Malla Reddy College of Engineering & Technology)
## 🎯 Objective: Implementation of a Real-Time Spatial Attendance System for CSE-AIML.

---

## 🏗️ 1. The Core Engineering Philosophy
From the outset, this project rejected the "spreadsheet" approach to attendance. Instead, we established a **Spatial Authentication Ideology**:

1.  **Relational NoSQL:** Firestore is used not as a dumping ground, but as a structured, relational backend. Distinct collections (`classrooms`, `faculty`, `subjects`, `students`) are connected via unique Primary Keys.
2.  **Absolute Time (24-Hour Strictness):** To enable server-side mathematical comparisons, all time values are stored in 24-hour format (e.g., `14:50`). This allows the system to determine "Is a class happening *now*?" in sub-milliseconds.
3.  **Flattened Spatial Grid:** We avoid deep nesting. The weekly timetable is flattened into individual "Slot" documents. Every single period for every section is a unique entry, making the "Current Session" lookup a single, high-speed query.
4.  **Hardware Anchors:** Security is tied to physical reality. SmartBoard MAC addresses and Student Device UUIDs (Fingerprints) prevent "proxy scanning" from outside the classroom.

---

## 🚀 2. Phase-by-Phase Execution

### **Phase 1: Student Base Ingestion (Sections A-E)**
*   **Action:** Ingested the complete student rosters for III Year CSE-AIML (Sections A, B, C, D, and E).
*   **Result:** Created 300+ student profiles and 300+ corresponding `users` auth records.
*   **ID Mapping:** Roll Numbers (e.g., `23N31A6645`) were used as the unique Document IDs to ensure zero collision.

### **Phase 2: Infrastructure & Curriculum (Labs & Subjects)**
*   **Action:** Registered the physical laboratories (1001, 4002, 4003, 4005, 4102) in the `CSE_MAIN_BLOCK`.
*   **Curriculum:** Defined the Year 2 and Year 3 Laboratory subjects (OS, CPP, FSD, BDA, PSD).
*   **Spatial Setup:** Assigned Sections A-E to their respective primary rooms (4208-4212) with localized GPS coordinates.

### **Phase 3: The Timetable Junction (ETL Process)**
*   **Action:** Ran a custom Python ETL script to translate the physical paper timetable into the `timetable_slots` collection.
*   **Logic:** Mapped faculty members to subjects and assigned them to specific time-space slots for Sections A, B, C, and D.

### **Phase 4: Hardware Trust Anchor (SmartBoard Registry)**
*   **Action:** Created the `device_registry` for SmartBoard hardware (MAXHUB units).
*   **Zero-Trust Loop:** Implemented hardware-to-room binding using `windows_device_id`.
*   **Security:** The system now validates that a QR code request for Room 4215 must originate from the specific physical hardware assigned to that room.

---

## ⚠️ 3. Critical Mistakes & Technical Pivots

A system this complex requires rigorous correction. We identified and fixed three major "hallucinations" in our initial build:

### **Mistake 1: The "Naive Time Slot" Drift**
*   **The Error:** Our first script assumed every class was a perfect 60-minute block starting at 09:30. It ignored the 10-minute Bio Break and 40-minute Lunch Break.
*   **Physical Reality Check:** The paper showed Slot 3 starting at 11:20 (not 11:30) and Slot 6 starting at 14:50 (not 15:30).
*   **The Fix:** We deleted the entire collection and rebuilt it with a **Strict Bell Schedule Dictionary** that accounts for every break and duration variation (50-min vs 60-min periods).

### **Mistake 2: Single Faculty vs. Lab Reality**
*   **The Error:** We initially used a single `faculty_id` string for each slot.
*   **Physical Reality Check:** Labs often have two or more professors (e.g., "Mr. Md.AZHAR / G Phani kumar").
*   **The Fix:** Migrated the schema to `faculty_ids: []` (Array). This allows multiple professors to hold "Administrative Authority" over a room simultaneously during lab sessions.

### **Mistake 3: Nested Architecture vs. Flattened Querying**
*   **The Error:** Early attempts considered nesting the timetable inside the `sections` document.
*   **The Pivot:** We moved to a **Flat NoSQL Architecture**. By making every slot a standalone document, we enable the server to find a class via `classroom_id` and `current_time` without loading a massive section profile.

---

## 📊 4. Current System State (Production Ready)

| Collection | Entity | Status |
| :--- | :--- | :--- |
| `students` | Sections A, B, C, D, E | **Complete** |
| `classrooms` | Rooms 4114, 4208, 4209, 4210, 4211, 4212, Labs | **Complete** |
| `faculty` | 20+ Registered Professors | **Complete** |
| `timetable_slots`| 144+ Normalized Spatial Documents | **Verified & Fixed** |

## 🏁 5. Conclusion
IntelliAttend is now synchronized with the **Physical Reality of MRCET**. The time-slots are precise, the faculty arrays are correct, and the spatial grid is flattened for maximum performance. This is no longer a database—it is a live, spatial-temporal engine for institutional integrity.
