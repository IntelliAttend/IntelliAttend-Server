# IntelliAttend User Roles

IntelliAttend is a multi-tenant SaaS platform with four roles: **Super Admin → College Admin → Faculty → Student**.

---

# Super Admin (Platform Owner)

The core technical team that owns the IntelliAttend platform.

**Platform Control:** Register/manage colleges, assign subscription plans, enable/disable tenants.

**System Config:** Configure QR lifespan, attendance window, GPS radius, anti-proxy rules.

**RBAC:** Define permissions per role — what each role can see and do.

**Governance:** Approve/revoke SmartBoards, bind boards to rooms.

**Operations:** Database migrations, emergency fixes, monitoring, anomaly detection, data restore.

**Endpoints:** `POST /api/v1/super-admin/*`

---

# College Admin (Client Side)

Principal's office / IT coordinator per college.

**Campus:** Manage departments, courses, academic years, classrooms, SmartBoards.

**Faculty:** Add/remove faculty, assign subjects, map faculty → classrooms → schedules.

**Students:** Import via CSV/ERP sync, assign to sections/subjects, deactivate graduated.

**Attendance:** View/download reports, handle manual correction requests (audit logged).

**Restricted from:** Database access, system config, QR algorithm control.

**Endpoints:** `POST /api/v1/admin/*`

---

# Faculty (Instructor)

Teacher taking the class.

**Session Lifecycle:** Start session → get OTP → enter OTP on SmartBoard → end session.

**Live Dashboard:** View real-time attendance count, seated grid.

**Special Cases:** Mark manual attendance with reason.

**Restricted from:** System rules, other faculty's data, QR logic.

**Endpoints:** `POST /api/v1/faculty/start_session`, `GET /api/v1/faculty/live_status/{session_id}`, `POST /api/v1/session/{session_id}/end`

---

# Student (End User)

Mobile app user scanning QR to mark attendance.

**Requirements:** Enable Bluetooth, Wi-Fi, GPS, biometric before scan.

**Flow:** Open app → scan QR from SmartBoard → sensors collected → attendance submitted.

**Can view:** Own attendance history.

**Cannot:** Re-scan, screenshot, proxy attendance, spoof location.

**Endpoints:** `POST /api/v1/student/mark-attendance`, `GET /api/v1/student/active-session`