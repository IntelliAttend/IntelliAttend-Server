/**
 * IntelliAttend Sync Pointer Cloud Functions
 *
 * THE LYNCHPIN: When any schedule-related document changes, this function
 * bumps the `last_updated` timestamp in `sync_pointers/{faculty_id}` for
 * every affected faculty. Mobile apps listen to this tiny document and
 * only download new data when the pointer moves.
 *
 * Deployment:
 *   cd cloud-functions
 *   firebase deploy --only functions
 *
 * Collections watched:
 *   - timetable_slots/{slotId}
 *   - timetable_overrides/{overrideId}
 *   - adhoc_sessions/{adhocId}
 *   - faculty/{facultyId}
 *   - subjects/{subjectId}
 *   - sections/{sectionId}
 *   - classrooms/{classroomId}
 */

const functions = require("firebase-functions");
const admin = require("firebase-admin");

admin.initializeApp();
const db = admin.firestore();

// ---------------------------------------------------------------------------
// Utility: Bump pointer for a list of faculty IDs
// ---------------------------------------------------------------------------

/**
 * Updates sync_pointers/{facultyId} with a new timestamp and changed_fields hint.
 * Uses batched writes (max 500 per batch) for efficiency.
 *
 * @param {string[]} facultyIds
 * @param {string} changedField - Hint about what changed (e.g. "timetable_slots")
 */
async function bumpPointers(facultyIds, changedField) {
  if (!facultyIds || facultyIds.length === 0) return;

  const uniqueIds = [...new Set(facultyIds)].filter(Boolean);
  functions.logger.info(
    `Bumping sync_pointers for ${uniqueIds.length} faculty: changed_field=${changedField}`
  );

  const BATCH_LIMIT = 500;
  const now = admin.firestore.Timestamp.now();

  for (let i = 0; i < uniqueIds.length; i += BATCH_LIMIT) {
    const batch = db.batch();
    const slice = uniqueIds.slice(i, i + BATCH_LIMIT);

    slice.forEach((fid) => {
      const ref = db.collection("sync_pointers").doc(fid);
      batch.set(
        ref,
        {
          last_updated: now,
          changed_fields: admin.firestore.FieldValue.arrayUnion(changedField),
          updated_at: now,
        },
        { merge: true }
      );
    });

    await batch.commit();
  }
}

// ---------------------------------------------------------------------------
// Helper: Extract unique faculty IDs from a list of timetable slot docs
// ---------------------------------------------------------------------------

/**
 * Reads faculty_ids, faculty_emails, and faculty_id fields from slot documents.
 *
 * @param {admin.firestore.QuerySnapshot|admin.firestore.DocumentSnapshot[]} slotDocs
 * @returns {string[]}
 */
function extractFacultyFromSlots(slotDocs) {
  const ids = new Set();
  for (const doc of slotDocs) {
    const data = doc.data();
    if (!data) continue;

    // faculty_ids array
    if (Array.isArray(data.faculty_ids)) {
      data.faculty_ids.forEach((f) => ids.add(f));
    }
    // faculty_emails array
    if (Array.isArray(data.faculty_emails)) {
      data.faculty_emails.forEach((f) => ids.add(f));
    }
    // faculty_id string
    if (typeof data.faculty_id === "string" && data.faculty_id) {
      ids.add(data.faculty_id);
    }
  }
  return [...ids];
}

// ---------------------------------------------------------------------------
// Helper: Resolve all faculty affected by a section change
// ---------------------------------------------------------------------------

/**
 * Finds all timetable slots that reference a given section, then extracts
 * the faculty IDs from those slots.
 *
 * @param {string} sectionId
 * @returns {Promise<string[]>}
 */
async function getFacultyForSection(sectionId) {
  const snapshot = await db
    .collection("timetable_slots")
    .where("section_id", "==", sectionId)
    .get();

  const slotDocs = snapshot.docs;
  return extractFacultyFromSlots(slotDocs);
}

// ---------------------------------------------------------------------------
// Helper: Resolve all faculty affected by a subject change
// ---------------------------------------------------------------------------

/**
 * Finds all timetable slots that reference a given subject, then extracts
 * the faculty IDs from those slots.
 *
 * @param {string} subjectId
 * @returns {Promise<string[]>}
 */
async function getFacultyForSubject(subjectId) {
  const snapshot = await db
    .collection("timetable_slots")
    .where("subject_id", "==", subjectId)
    .get();

  const slotDocs = snapshot.docs;
  return extractFacultyFromSlots(slotDocs);
}

// ---------------------------------------------------------------------------
// Helper: Resolve all faculty affected by a classroom change
// ---------------------------------------------------------------------------

/**
 * Finds all timetable slots that reference a given classroom, then extracts
 * the faculty IDs from those slots.
 *
 * @param {string} classroomId
 * @returns {Promise<string[]>}
 */
async function getFacultyForClassroom(classroomId) {
  const snapshot = await db
    .collection("timetable_slots")
    .where("classroom_id", "==", classroomId)
    .get();

  const slotDocs = snapshot.docs;
  return extractFacultyFromSlots(slotDocs);
}

// ===========================================================================
// TRIGGER 1: timetable_slots/{slotId}
// ===========================================================================

exports.onTimetableSlotChange = functions.firestore
  .document("timetable_slots/{slotId}")
  .onWrite(async (change, context) => {
    try {
      const afterData = change.after.data();
      const beforeData = change.before.data();

      // Collect faculty from both before and after states (handles deletions too)
      const facultyIds = [];

      if (beforeData) {
        facultyIds.push(...extractFacultyFromSlots([change.before]));
      }
      if (afterData) {
        facultyIds.push(...extractFacultyFromSlots([change.after]));
      }

      await bumpPointers(facultyIds, "timetable_slots");
    } catch (error) {
      functions.logger.error("onTimetableSlotChange error:", error);
    }
  });

// ===========================================================================
// TRIGGER 2: timetable_overrides/{overrideId}
// ===========================================================================

exports.onTimetableOverrideChange = functions.firestore
  .document("timetable_overrides/{overrideId}")
  .onWrite(async (change, context) => {
    try {
      const afterData = change.after.data();
      const beforeData = change.before.data();

      const facultyIds = [];

      // Resolve affected faculty via the slot_id referenced in the override
      const slotIds = new Set();
      if (beforeData?.slot_id) slotIds.add(beforeData.slot_id);
      if (afterData?.slot_id) slotIds.add(afterData.slot_id);

      // Also check substitute_id if present
      if (afterData?.substitute_id) facultyIds.push(afterData.substitute_id);
      if (beforeData?.substitute_id) facultyIds.push(beforeData.substitute_id);

      // Fetch slots to get their faculty
      for (const slotId of slotIds) {
        const slotDoc = await db.collection("timetable_slots").doc(slotId).get();
        if (slotDoc.exists) {
          facultyIds.push(...extractFacultyFromSlots([slotDoc]));
        }
      }

      await bumpPointers(facultyIds, "timetable_overrides");
    } catch (error) {
      functions.logger.error("onTimetableOverrideChange error:", error);
    }
  });

// ===========================================================================
// TRIGGER 3: adhoc_sessions/{adhocId}
// ===========================================================================

exports.onAdhocSessionChange = functions.firestore
  .document("adhoc_sessions/{adhocId}")
  .onWrite(async (change, context) => {
    try {
      const afterData = change.after.data();
      const beforeData = change.before.data();

      const facultyIds = [];

      if (beforeData?.faculty_id) facultyIds.push(beforeData.faculty_id);
      if (afterData?.faculty_id) facultyIds.push(afterData.faculty_id);

      await bumpPointers(facultyIds, "adhoc_sessions");
    } catch (error) {
      functions.logger.error("onAdhocSessionChange error:", error);
    }
  });

// ===========================================================================
// TRIGGER 4: faculty/{facultyId}
// ===========================================================================

exports.onFacultyChange = functions.firestore
  .document("faculty/{facultyId}")
  .onWrite(async (change, context) => {
    try {
      const facultyId = context.params.facultyId;
      // Direct pointer bump — this faculty's own profile changed
      await bumpPointers([facultyId], "faculty_profile");
    } catch (error) {
      functions.logger.error("onFacultyChange error:", error);
    }
  });

// ===========================================================================
// TRIGGER 5: sections/{sectionId}
// ===========================================================================

exports.onSectionChange = functions.firestore
  .document("sections/{sectionId}")
  .onWrite(async (change, context) => {
    try {
      const before = change.before.data();
      const after = change.after.data();

      // Skip if it's not a deletion and important fields haven't changed (P1)
      if (before && after && before.name === after.name && before.year === after.year) {
        return null;
      }

      // Section name/year changed → all faculty teaching this section are affected
      const facultyIds = await getFacultyForSection(context.params.sectionId);
      await bumpPointers(facultyIds, "sections");
    } catch (error) {
      functions.logger.error("onSectionChange error:", error);
    }
    return null;
  });

// ===========================================================================
// TRIGGER 6: subjects/{subjectId}
// ===========================================================================

exports.onSubjectChange = functions.firestore
  .document("subjects/{subjectId}")
  .onWrite(async (change, context) => {
    try {
      const before = change.before.data();
      const after = change.after.data();

      // Skip if it's not a deletion and important fields haven't changed (P1)
      if (before && after && before.name === after.name && before.code === after.code) {
        return null;
      }

      // Subject name/code changed → all faculty teaching this subject are affected
      const facultyIds = await getFacultyForSubject(context.params.subjectId);
      await bumpPointers(facultyIds, "subjects");
    } catch (error) {
      functions.logger.error("onSubjectChange error:", error);
    }
    return null;
  });

// ===========================================================================
// TRIGGER 7: classrooms/{classroomId}
// ===========================================================================

exports.onClassroomChange = functions.firestore
  .document("classrooms/{classroomId}")
  .onWrite(async (change, context) => {
    try {
      const before = change.before.data();
      const after = change.after.data();

      // Skip if it's not a deletion and important fields haven't changed (P1)
      if (before && after && before.room_number === after.room_number) {
        return null;
      }

      // Classroom room_number changed → all faculty with slots in this room
      const facultyIds = await getFacultyForClassroom(context.params.classroomId);
      await bumpPointers(facultyIds, "classrooms");
    } catch (error) {
      functions.logger.error("onClassroomChange error:", error);
    }
    return null;
  });

// ===========================================================================
// HTTP Endpoint: Manual pointer bump (for admin tools / migrations)
// ===========================================================================

/**
 * POST /bumpPointer
 * Body: { "faculty_ids": ["fac001", "fac002"], "reason": "manual_trigger" }
 *
 * Useful for admin panel or bulk invalidation.
 */
// ===========================================================================
// AUDIT: PendingAudit hourly re-verification job (via Cloud Scheduler)
// ===========================================================================

/**
 * Scheduled function that runs every hour via Cloud Scheduler.
 * Calls the server's audit/pending endpoint to re-verify offline scans.
 *
 * Deployment:
 *   gcloud scheduler jobs create http intelliattend-pending-audit \
 *     --schedule="0 * * * *" \
 *     --uri="https://your-region-YOUR_PROJECT_ID.cloudfunctions.net/pendingAuditJob" \
 *     --http-method=POST \
 *     --oidc-service-account-email=your-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com \
 *     --oidc-token-audience="https://your-region-YOUR_PROJECT_ID.cloudfunctions.net/pendingAuditJob"
 *
 * Alternatively, deploy via Firebase:
 *   firebase deploy --only functions:pendingAuditJob
 */
exports.pendingAuditJob = functions.https.onRequest(async (req, res) => {
  const ALLOWED_ORIGIN = process.env.ALLOWED_ORIGIN || "https://admin.intelliattend.com";
  res.set("Access-Control-Allow-Origin", ALLOWED_ORIGIN);
  res.set("Access-Control-Allow-Methods", "POST, OPTIONS");
  res.set("Access-Control-Allow-Headers", "Content-Type, Authorization");

  if (req.method === "OPTIONS") {
    res.status(204).send("");
    return;
  }

  if (req.method !== "POST") {
    res.status(405).send("Method not allowed");
    return;
  }

  const authHeader = req.headers.authorization || "";
  if (!authHeader.startsWith("Bearer ")) {
    res.status(401).json({ error: "Missing or invalid Authorization header" });
    return;
  }

  try {
    const idToken = authHeader.split("Bearer ")[1];
    const decoded = await admin.auth().verifyIdToken(idToken);
    const email = decoded.email || "";
    if (!email.endsWith("@intelliattend.com") && decoded.email !== process.env.SCHEDULER_SA_EMAIL) {
      res.status(403).json({ error: "Forbidden: not an authorized service account" });
      return;
    }
  } catch (err) {
    functions.logger.error("pendingAuditJob auth failed:", err);
    res.status(401).json({ error: "Invalid or expired token" });
    return;
  }

  try {
    const { default: fetch } = await import("node-fetch");

    // The server's internal audit endpoint.
    // In production, this is the Cloud Run service URL.
    const serverUrl = process.env.SERVER_URL || "http://localhost:8000";
    const adminToken = process.env.ADMIN_API_KEY || "";

    const response = await fetch(`${serverUrl}/api/v1/attendance/audit/pending`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Authorization": `Bearer ${adminToken}`,
      },
    });

    if (!response.ok) {
      functions.logger.error(
        "Pending audit call failed: %d %s",
        response.status,
        await response.text()
      );
      res.status(502).json({ error: "Audit server returned error" });
      return;
    }

    const result = await response.json();
    functions.logger.info("Pending audit completed: %j", result);

    res.status(200).json(result);
  } catch (error) {
    functions.logger.error("pendingAuditJob error:", error);
    res.status(500).json({ error: "Internal server error" });
  }
});

exports.bumpPointerManual = functions.https.onRequest(async (req, res) => {
  const ALLOWED_ORIGIN = process.env.ALLOWED_ORIGIN || "https://admin.intelliattend.com";
  res.set("Access-Control-Allow-Origin", ALLOWED_ORIGIN);
  res.set("Access-Control-Allow-Methods", "POST, OPTIONS");
  res.set("Access-Control-Allow-Headers", "Content-Type, Authorization");

  if (req.method === "OPTIONS") {
    res.status(204).send("");
    return;
  }

  if (req.method !== "POST") {
    res.status(405).send("Method not allowed");
    return;
  }

  const authHeader = req.headers.authorization || "";
  if (!authHeader.startsWith("Bearer ")) {
    res.status(401).json({ error: "Missing or invalid Authorization header" });
    return;
  }

  try {
    const idToken = authHeader.split("Bearer ")[1];
    const decoded = await admin.auth().verifyIdToken(idToken);
    const role = decoded.role || decoded.admin || "";
    if (role !== "admin" && role !== "super_admin") {
      res.status(403).json({ error: "Forbidden: admin role required" });
      return;
    }
  } catch (err) {
    functions.logger.error("bumpPointerManual auth failed:", err);
    res.status(401).json({ error: "Invalid or expired token" });
    return;
  }

  try {
    const { faculty_ids, reason } = req.body;

    if (!faculty_ids || !Array.isArray(faculty_ids) || faculty_ids.length === 0) {
      res.status(400).json({ error: "faculty_ids array is required" });
      return;
    }

    await bumpPointers(faculty_ids, reason || "manual");

    res.status(200).json({
      success: true,
      faculty_count: faculty_ids.length,
      reason: reason || "manual",
    });
  } catch (error) {
    functions.logger.error("bumpPointerManual error:", error);
    res.status(500).json({ error: "Internal server error" });
  }
});
