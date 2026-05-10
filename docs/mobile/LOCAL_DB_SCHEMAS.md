# IntelliAttend Faculty — Local Database Schemas (Room)

**Target:** Android (Kotlin + Room)
**Alternative:** For Flutter/Isar, use the equivalent types listed in comments.

---

## 1. Faculty Profile

```kotlin
@Entity(tableName = "faculty_profile")
data class FacultyProfile(
    @PrimaryKey
    val facultyId: String,
    val name: String,
    val email: String,
    val departmentId: String,
    val designation: String?,
    val profilePicUrl: String?,
    val isRegistered: Boolean = false,
    val deviceId: String? = null,
    val lastSyncedAt: String? = null
)

@Dao
interface FacultyProfileDao {
    @Query("SELECT * FROM faculty_profile LIMIT 1")
    suspend fun getProfile(): FacultyProfile?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(profile: FacultyProfile)

    @Query("DELETE FROM faculty_profile")
    suspend fun clear()
}
```

---

## 2. Timetable Slots

```kotlin
@Entity(tableName = "timetable_slots")
data class TimetableSlot(
    @PrimaryKey
    val slotId: String,
    val dayOfWeek: String,       // "Monday", "Tuesday", ...
    val startTime: String,       // "09:00"
    val endTime: String,         // "10:00"
    val subjectId: String,
    val subjectName: String,
    val subjectCode: String,
    val sectionId: String,
    val sectionName: String,
    val classroomId: String,
    val roomNumber: String,
    val isLab: Boolean = false,
    val source: String = "schedule", // "schedule" | "substitution" | "adhoc"
    val updatedAt: String? = null
)

@Dao
interface TimetableSlotDao {
    @Query("SELECT * FROM timetable_slots ORDER BY dayOfWeek, startTime")
    fun getAllSlots(): Flow<List<TimetableSlot>>

    @Query("SELECT * FROM timetable_slots WHERE dayOfWeek = :day ORDER BY startTime")
    suspend fun getSlotsForDay(day: String): List<TimetableSlot>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(slots: List<TimetableSlot>)

    @Query("DELETE FROM timetable_slots")
    suspend fun clearAll()

    @Query("SELECT COUNT(*) FROM timetable_slots")
    suspend fun count(): Int
}
```

---

## 3. Subjects

```kotlin
@Entity(tableName = "subjects")
data class Subject(
    @PrimaryKey
    val subjectId: String,
    val subjectName: String,
    val subjectCode: String,
    val subjectType: String? = null, // "theory", "lab", etc.
    val credits: Int = 0
)

@Dao
interface SubjectDao {
    @Query("SELECT * FROM subjects WHERE subjectId = :id")
    suspend fun getById(id: String): Subject?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(subjects: List<Subject>)

    @Query("SELECT * FROM subjects")
    suspend fun getAll(): List<Subject>
}
```

---

## 4. Sections

```kotlin
@Entity(tableName = "sections")
data class Section(
    @PrimaryKey
    val sectionId: String,
    val sectionName: String,
    val year: Int,
    val departmentId: String? = null
)

@Dao
interface SectionDao {
    @Query("SELECT * FROM sections WHERE sectionId = :id")
    suspend fun getById(id: String): Section?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(sections: List<Section>)
}
```

---

## 5. Classrooms

```kotlin
@Entity(tableName = "classrooms")
data class Classroom(
    @PrimaryKey
    val classroomId: String,
    val roomNumber: String,
    val building: String? = null,
    val capacity: Int = 0
)

@Dao
interface ClassroomDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(classrooms: List<Classroom>)
}
```

---

## 6. Student Rosters

```kotlin
@Entity(
    tableName = "student_rosters",
    primaryKeys = ["studentId", "sectionId", "subjectId"]
)
data class StudentRoster(
    val studentId: String,
    val name: String,
    val rollNumber: String,
    val email: String,
    val sectionId: String,
    val subjectId: String,
    val cohortKey: String // "{sectionId}_{subjectId}" — for quick lookup
)

@Dao
interface StudentRosterDao {
    @Query("SELECT * FROM student_rosters WHERE cohortKey = :cohortKey ORDER BY rollNumber")
    fun getStudentsByCohort(cohortKey: String): Flow<List<StudentRoster>>

    @Query("SELECT * FROM student_rosters WHERE sectionId = :sectionId ORDER BY rollNumber")
    suspend fun getStudentsBySection(sectionId: String): List<StudentRoster>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(students: List<StudentRoster>)

    @Query("DELETE FROM student_rosters WHERE cohortKey = :cohortKey")
    suspend fun deleteByCohort(cohortKey: String)

    @Query("DELETE FROM student_rosters")
    suspend fun clearAll()
}
```

---

## 7. Ad-hoc Sessions

```kotlin
@Entity(tableName = "adhoc_sessions")
data class AdhocSession(
    @PrimaryKey
    val adhocId: String,
    val facultyId: String,
    val subjectId: String,
    val subjectName: String,
    val sectionId: String,
    val sectionName: String,
    val classroomId: String,
    val roomNumber: String,
    val date: String,       // "2026-05-05"
    val startTime: String,  // "14:00"
    val endTime: String,    // "15:00"
    val reason: String? = null,
    val createdAt: String? = null
)

@Dao
interface AdhocSessionDao {
    @Query("SELECT * FROM adhoc_sessions ORDER BY date, startTime")
    fun getAllAdhoc(): Flow<List<AdhocSession>>

    @Query("SELECT * FROM adhoc_sessions WHERE date = :date")
    suspend fun getForDate(date: String): List<AdhocSession>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(sessions: List<AdhocSession>)

    @Query("DELETE FROM adhoc_sessions")
    suspend fun clearAll()
}
```

---

## 8. Attendance Records (Local-First)

```kotlin
@Entity(
    tableName = "attendance_records",
    indices = [
        Index(value = ["sessionId", "studentId"], unique = true),
        Index(value = ["synced"])
    ]
)
data class AttendanceRecord(
    @PrimaryKey(autoGenerate = true)
    val id: Int = 0,
    val studentId: String,
    val studentName: String,
    val rollNumber: String,
    val sessionId: String,
    val subjectName: String,
    val status: String,         // "present" | "absent"
    val timestamp: String,      // ISO format — when faculty marked it
    val synced: Boolean = false,
    val syncError: String? = null
)

@Dao
interface AttendanceRecordDao {
    @Query("SELECT * FROM attendance_records WHERE sessionId = :sessionId ORDER BY rollNumber")
    fun getBySession(sessionId: String): Flow<List<AttendanceRecord>>

    @Query("SELECT * FROM attendance_records WHERE synced = 0 ORDER BY timestamp")
    suspend fun getUnsyncedRecords(): List<AttendanceRecord>

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insert(record: AttendanceRecord): Long

    @Update
    suspend fun update(record: AttendanceRecord)

    @Query("UPDATE attendance_records SET synced = 1, syncError = NULL WHERE id = :id")
    suspend fun markSynced(id: Int)

    @Query("UPDATE attendance_records SET syncError = :error WHERE id = :id")
    suspend fun markFailed(id: Int, error: String)

    @Query("SELECT COUNT(*) FROM attendance_records WHERE sessionId = :sessionId AND status = 'present'")
    fun getPresentCount(sessionId: String): Flow<Int>

    @Query("SELECT COUNT(*) FROM attendance_records WHERE sessionId = :sessionId")
    fun getTotalCount(sessionId: String): Flow<Int>
}
```

---

## 9. Sync Metadata (Single Row)

```kotlin
@Entity(tableName = "sync_metadata")
data class SyncMetadata(
    @PrimaryKey
    val id: Int = 0, // Always 0 — single row
    val lastUpdated: String?,          // Server's last_updated timestamp
    val lastSyncAttempt: String?,      // When we last tried to sync
    val isFirstSyncComplete: Boolean = false,
    val syncStatus: String = "idle"    // "idle" | "syncing" | "error"
)

@Dao
interface SyncMetadataDao {
    @Query("SELECT * FROM sync_metadata LIMIT 1")
    suspend fun get(): SyncMetadata?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(metadata: SyncMetadata)

    @Query("UPDATE sync_metadata SET lastUpdated = :ts, lastSyncAttempt = :now, isFirstSyncComplete = 1, syncStatus = 'idle'")
    suspend fun markSyncComplete(ts: String, now: String)

    @Query("UPDATE sync_metadata SET syncStatus = 'error', lastSyncAttempt = :now")
    suspend fun markSyncError(now: String)
}
```

---

## Room Database Setup

```kotlin
@Database(
    entities = [
        FacultyProfile::class,
        TimetableSlot::class,
        Subject::class,
        Section::class,
        Classroom::class,
        StudentRoster::class,
        AdhocSession::class,
        AttendanceRecord::class,
        SyncMetadata::class
    ],
    version = 1,
    exportSchema = true
)
abstract class IntelliAttendDatabase : RoomDatabase() {
    abstract fun facultyProfileDao(): FacultyProfileDao
    abstract fun timetableSlotDao(): TimetableSlotDao
    abstract fun subjectDao(): SubjectDao
    abstract fun sectionDao(): SectionDao
    abstract fun classroomDao(): ClassroomDao
    abstract fun studentRosterDao(): StudentRosterDao
    abstract fun adhocSessionDao(): AdhocSessionDao
    abstract fun attendanceRecordDao(): AttendanceRecordDao
    abstract fun syncMetadataDao(): SyncMetadataDao

    companion object {
        @Volatile private var INSTANCE: IntelliAttendDatabase? = null

        fun getInstance(context: Context): IntelliAttendDatabase {
            return INSTANCE ?: synchronized(this) {
                Room.databaseBuilder(
                    context.applicationContext,
                    IntelliAttendDatabase::class.java,
                    "intelliattend_faculty.db"
                )
                    .fallbackToDestructiveMigration()
                    .build()
                    .also { INSTANCE = it }
            }
        }
    }
}
```

---

## Flutter/Isar Equivalents

| Room Type | Isar Type | Notes |
|-----------|-----------|-------|
| `@PrimaryKey` | `@Id` | Isar uses `Int` or `String` IDs |
| `@Entity(tableName)` | `@Collection(name)` | Same concept |
| `OnConflictStrategy.REPLACE` | `isar.writeTxnSync { isar.collection.putSync(obj) }` | Upsert in Isar |
| `Flow<List<T>>` | `collection.watch()` | Isar returns `Flow` natively |
| `@Index` | `@Index` | Same annotation |
| `@Query` | `collection.where().filter().findAll()` | Isar uses fluent API |
| `autoGenerate` | `@Id(assignable: false)` | Auto-increment in Isar |
