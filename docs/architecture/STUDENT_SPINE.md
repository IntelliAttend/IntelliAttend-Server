# The Student Spine — admission to Transfer Certificate

> **Product:** *The Intelligent Campus Operating Platform.*
> **Rule:** whatever a campus does, the platform does it. No operation is delegated to a third-party product, and no stage of the student's life is served by a disconnected system.
> **Scope of this document:** the single student's journey from first enquiry to the Transfer Certificate, stage by stage, with the entities, the workflow, the documents, the notifications and the reports each stage owes the school.

This is the contract the platform is built to. Every module that is not on this spine either supports the spine (attendance, syllabus, transport, board) or is an accessory (stores, discipline, delegation, feedback).

---

## 0. The spine at a glance

```
  STAGE 0   Enquiry / Application         → enquiry no, application no
  STAGE 1   Admission                      → admission no, seat, section, roll no
  STAGE 2   Fee agreement & first payment → invoice, receipt
  STAGE 3   Onboarding                     → ID card, books, uniform, transport, hostel
  STAGE 4   Daily life                     → attendance, syllabus progress, leave, discipline
  STAGE 5   Assessment                     → exam calendar, seat no, marks, grades
  STAGE 6   Progress & promotion           → report card, promotion
  STAGE 7   Mid-course change              → section change, campus change, course change
  STAGE 8   Exit                           → dues clearance, documents, TC, study certificate
  STAGE 9   Afterlife                      → alumni record
```

Each stage is **one row of state**, not a screen. A stage is complete when its workflow instance reaches its terminal state. Nothing advances on a screen's say-so.

---

## 1. The four platform services every stage uses

Built already (see `app/core/workflow.py`, `app/services/system/document_series_service.py`):

| Service | Table | What the spine uses it for |
|---|---|---|
| **WorkflowEngine** | `workflow_definitions`, `workflow_transitions`, `workflow_instances` | Every stage has approvals. A stage is a seeded flow; a transition is `(from_state, action) -> to_state` with a capability gate, an SLA and a terminal flag. |
| **DocumentSeries** | `document_series` | Every number the school prints: application no, admission no, receipt no, certificate no, TC no. Gapless, scoped by institution → campus → fiscal year. |
| **EventBus** (next) | `domain_events` | Cross-module effects (admission commit → fee template applied; absence → parent notified; promotion → section enrolled) as idempotent subscribers, not hand-written call sites. |
| **ReportEngine** (next) | `report_definitions`, `report_column_defs` | Every stage owes reports (admission register, fee receipt register, TC register). A report is a definition, not a page. |

### The approval flows, seeded
`scripts/seed_workflows.py` ships five:

| Code | States |
|---|---|
| `admission.approval` | draft → registered → fee_agreed → approved → student (with reject/cancel) |
| `fee.refund` | requested → approved → paid (with reject/cancel) |
| `student.promotion` | proposed → approved → promoted (with reject/cancel) |
| `student.withdrawal` | requested → approved → withdrawn (with reject/cancel) |
| `exit.tc` | requested → cleared → approved → issued (with reject/cancel) |

Note the shape: **submit → approve → terminal**, plus cancel and reject, everywhere. A client renders one action bar for every approval in the platform.

---

## 2. Stage 0 — Enquiry / Application

**Purpose:** capture interest before a student exists, and filter it.

**Data:** `admissions` (the record), `admission_guardians`, `admission_previous_education`, `admission_enquiries`. Fields in groups, not columns: *applicant* (name, DOB, gender, address, photo), *guardian* (name, relation, phone, email, occupation), *academic* (previous school, class sought, previous marks), *medical* (allergies, chronic conditions, medication), *office_use* (counsellor, remarks, source, campaign).

**Documents:** application number (`document_series: application`).

**Workflow:** `admission.approval` — `draft → submit → registered`.

**Notifications:** enquiry acknowledgement to the guardian; enquiry SMS.

**Reports:** enquiry register, enquiry source/funnel analysis.

**Competitor parity (SKOOL4U):** enquiry entry → send-for-approval → approval → approved list, per programme, with office-use fields and enquiry fee. We adopt the *flow*; we replace the six per-programme page families with **one record and role-scoped field groups**.

---

## 3. Stage 1 — Admission

**Purpose:** turn an approved enquiry into a student with a seat.

**Data:** `admissions` (continues), `admissions.allotments` (section, roll number, campus, batch, programme), `admissions.subjects` (elective choice where `curriculum_item.enrollment_policy = student_choice`).

**Documents:** admission number (`document_series: admission`), admission letter, provisional allotment letter.

**Workflow:** `admission.approval` — `registered → agree_fee → fee_agreed → approve → approved → enrol → student`.

**The cascade (EventBus):** `admission.committed` fires once. Subscribers: apply the fee template, reserve the seat, create the ID-card request, raise the onboarding checklist, notify the guardian. *SKOOL4U does this in three hand-written call sites inside three different completion handlers — one per save button. We do it once, transactionally, idempotently.*

**Notifications:** admission confirmation, seat allotment, reporting date and uniform list.

**Reports:** admission register, seat-allotment sheet, roll-number allotment sheet, admission statistics by source/campus/class.

---

## 4. Stage 2 — Fee agreement and first payment

**Purpose:** agree what the student owes, collect the first instalment, and prove it.

**Data:** `fee_structures` (firm → head → detail), `fee_agreements` (per student), `fee_invoices`, `fee_receipts`, `fee_refunds`.

**Documents:** invoice number, receipt number (`document_series: fee_receipt`), debit note, credit note.

**Workflow:** invoice issue → payment → receipt; refunds via `fee.refund` (`requested → approve → pay`).

**Notifications:** fee due reminder, receipt confirmation, refund status.

**Reports:** receipt register, daily cash collection, dues list, agreement-vs-paid-vs-due (student / head / firm / branch), fee due certificate.

**Competitor parity:** SKOOL4U has ~120 fee operations and hard-wires online payment to **SBI**. We build the same depth on WorkflowEngine + DocumentSeries, and make the gateway pluggable.

**Dependency note:** online payment needs a gateway. Per the no-external-dependency rule, the gateway is an **adapter interface we own** with one built-in implementation; the school can run with cash/cheque only and add a gateway later.

---

## 5. Stage 3 — Onboarding

**Purpose:** get the student physically and digitally equipped.

**Data:** `checklist_templates`, `checklist_instances`, `checklist_items` (status, date, remark, by). Two families, exactly as SKOOL4U does it:
- **Issue checklist** — what we hand over: TC, books, uniform, ID card, bus pass.
- **Collect checklist** — what we collect: fees, documents, previous school records.

**Documents:** ID card, bus pass, hostel allotment letter.

**Workflow:** checklist items close individually; the stage completes when the admission workflow reaches `student`.

**Notifications:** "bring these on day one" to the guardian.

**Reports:** onboarding checklist status, ID card issued/pending.

**Competitor parity:** SKOOL4U hard-codes two checklist families inside the admission page. We make one generic checklist module usable at admission, fee collection, hostel allotment, issue desk and exam hall.

---

## 6. Stage 4 — Daily life

**Purpose:** the years in between. *This is where IntelliAttend already lives.*

| Concern | We own it | Status |
|---|---|---|
| Attendance | Session lifecycle, teacher authority, board display, offline sync, corrections | **shipping** |
| Timetable | Period grids, timetable versions, overrides, scope chain | **shipping** |
| Syllabus | Regulations, units, topics, lab experiments, course outcomes, topic completion | **shipping** |
| Leave | Apply → approve → cancel, quotas | **shipping** |
| Notifications | App + WhatsApp + FCM, preferences, delivery log | **shipping** |
| Transport | Bus device, trip, boarding, tap, live position | **shipping** |
| Documents & resources | Library, push to session/section/board | **shipping** |
| Discipline | Category → master → transaction | **to build** |
| Progress | Attendance %, streak, at-risk, top | **shipping** |

---

## 7. Stage 5 — Assessment

**Purpose:** examine, grade, publish.

**Data:** `exam_cycles`, `exam_schedules` (period grid reuse), `exam_seating`, `exam_registrations`, `exam_marks`, `grade_scales` (category → structure → grade), `report_cards`.

**Documents:** seat number, hall ticket, marks statement, report card, progress report.

**Workflow:** schedule publish → seating allocation → marks entry → evaluation → publish. Revaluation and grace marks are workflow instances.

**Notifications:** exam schedule, hall ticket, result published.

**Reports:** marks statement, class/subject analysis, toppers, pass percentage, exam absentee list, revaluation.

**Status:** the `examinations` module is a **reserved entitlement slot** — the slot, the dependency and the plan membership exist; the routes do not. This is the first reserved slot to ship.

**Why we can be better than SKOOL4U here:** their exam pipeline needs `DigitalSchool.Exams.*` + a 60-operation EVMS paper-custody chain, because their client is a desktop app on a teacher's machine. We own the **SmartBoard** and the **faculty phone**, so the exam-day screen is a product we can ship in a way they cannot copy without new hardware.

---

## 8. Stage 6 — Progress and promotion

**Purpose:** move the student up, and prove they earned it.

**Data:** `report_cards` (configurable columns and formulas), `promotions`, `academic_progress` (credit-based for higher-ed, annual-grade for K-12).

**Documents:** report card, progress report, promotion order.

**Workflow:** `student.promotion` — `proposed → approve → apply → promoted`.

**The cascade (EventBus):** `promotion.applied` → move section, roll number, timetable, enrollments, carry dues, update ID card, notify guardian.

**Reports:** promotion register, academic performance report, slow-learner report.

---

## 9. Stage 7 — Mid-course change

**Purpose:** reality moves. A student changes section, campus, programme or session.

**Data:** `section_changes`, `campus_changes`, `course_changes`, `session_changes`.

**Workflow:** each is a request → approve → apply, on the same engine.

**Notifications:** new section, new timetable, new ID card.

**Reports:** transfer register, campus-change register.

**Competitor parity:** SKOOL4U has `Insert_Adm_Class_Campus_Change` / `Approval_Adm_Class_Campus_Change` / `Insert_PromotionStudents` / `Cancel_PromotionStudents` as separate bespoke operations. We get all four from two seeded flows.

---

## 10. Stage 8 — Exit

**Purpose:** the hardest part of school operations, and the one schools judge us on.

**Data:** `exit_requests`, `dues_clearances`, `exit_documents` (TC, study certificate, custodian certificate, migration certificate, bonafide), `conduct_clearances`, `alumni_records`.

**Documents:** TC number (`document_series: tc`), study certificate, bonafide letter, migration certificate.

**Workflow:** `exit.tc` — `requested → clear_dues → cleared → approve → approved → issue → issued`.

**The clearance gate:** a transfer certificate is issued only when
1. all dues are cleared (fee module says so — not a manual tick),
2. the issue checklist is closed,
3. the library/books are returned,
4. the conduct record has no blocking entry,
5. an approver with `tc:approve` signs.

**Notifications:** dues reminder, clearance status, TC issued, alumni welcome.

**Reports:** TC register, dues-clearance register, alumni list, leaver analysis.

**Competitor parity:** SKOOL4U's TC is `Insert_TransferCertificate` / `Delete_TransferCertificate` / `getTransferCertificateList` — a certificate row and a list. **They do not gate the TC on dues, documents or conduct.** We do. This is the single most valuable operational improvement in the spine.

---

## 11. Stage 9 — Afterlife

**Purpose:** the student leaves; the relationship should not.

**Data:** `alumni_records` (contact, course, year of graduation, current employer, consent flags), `alumni_events`, `alumni_donations` (if the school wants it).

**Notifications:** alumni events, batch reunions.

**Reports:** alumni directory, batch statistics.

**Status:** not planned. Deliberately last — but the exit stage must write the alumni record so this is a pure read surface later.

---

## 12. What the spine requires from the platform (the backlog)

### Already built ✅
- [x] `workflow_definitions` / `workflow_transitions` / `workflow_instances` + engine + API
- [x] `document_series` + gapless allocator + API
- [x] Capability gates for `admission:*`, `refund:*`, `promotion:approve`, `withdrawal:approve`, `tc:*`
- [x] Five seeded flows covering admission, refund, promotion, withdrawal, TC
- [x] `domain_events` transactional outbox (`app/core/outbox.py`) — atomic with the state change, at-least-once delivery, dedupe key, tenant-scoped
- [x] Generic checklist module (`checklist_templates` / `checklist_instances` / `checklist_items`) with issue and collect families, and a close gate that refuses while a required item is outstanding
- [x] `admissions` module — one record from enquiry to enrolment, field groups, workflow-driven, allocation via DocumentSeries, enrolment via one `admission.committed` event
- [x] `fees` module — catalogue, structures, agreements, collection, refunds, and a ledger that computes dues (agreed − paid − adjusted) rather than storing them
- [x] `exit` module — the clearance gate: dues (from the ledger), documents, conduct. A transfer certificate cannot be issued until every gate is clear
- [x] **Typed institution settings** (`institution_settings` + `app/core/settings.py`) — 8 registered keys, each with a type, a default and a validator. No free-form settings, no unregistered keys
- [x] **Scope-chain resolver** (`app/core/scope.py`) — section → program → department → campus → institution, most specific first
- [x] **Shared identity helper** (`app/core/identity.py`) — one way to derive a tenant-scoped user id and email domain
- [x] `admissions` and `fees` entitlements — shipped, part of the `campus_core` plan
- [x] 84 tests across the workflow engine, document series, outbox, checklists, settings, scope chain, admission spine, fee ledger, cascade and exit gate; full suite green (444 passed); ruff clean

### The spine, stage by stage
| Stage | Module | State |
|---|---|---|
| 0 Enquiry | admissions | ✅ |
| 1 Admission | admissions | ✅ |
| 2 Fee agreement & payment | fees | ✅ |
| 3 Onboarding | checklist | ✅ |
| 4 Daily life | attendance / syllabus / transport / leaves | ✅ (pre-existing) |
| 5 Assessment | examinations | ✅ |
| 6 Progress & promotion | progression | ✅ |
| 7 Mid-course change | progression | ✅ |
| 8 Exit / TC | exit | ✅ |
| 9 Alumni | progression | ✅ |

**The spine is complete: enquiry → TC → alumni.**

### What progression adds
Promotion and transfer share one shape — *request → workflow → approve → apply* —
and the **change is applied by a subscriber reacting to one event**, never by
the request handler. So the office screen, a year-end bulk run and an import
all take exactly the same code path, and there is one implementation to audit.

* **Promotion** moves the section, the programme, the roll number and the
  enrolments together: the old enrolments close, a new one opens.
* **Transfer** moves the student sideways (section, campus, programme,
  session) the same way.
* **Alumni** is written when the exit documents are issued, so stage 9 is a
  pure read surface.

### The four outbox subscribers now running
| Event | Effect |
|---|---|
| `admission.committed` | applies the agreed fee structure |
| `student.promoted` | moves the student into the new class |
| `student.transferred` | moves the student sideways |
| `exit.documents_issued` | writes the alumni record |

### What the report engine adds
The incumbent has **212 report types**, each a hand-written screen wired to a
stored procedure. Every new report there is a code change and a deployment.

Here **a report is data, not a page** — four rows:

| Table | Holds |
|---|---|
| `report_definitions` | what the report is and which entity it reads |
| `report_column_defs` | the columns — a field, or a formula over the row |
| `report_templates` | how it renders (json, csv, xlsx, html) |
| `report_saved_views` | one person's column selection for one scope |

So a school asking for *"the dues list with the campus column first and the
fee-head breakdown hidden"* is a **saved view**, not a feature request. A
genuinely new report is a definition plus columns — no code, no deployment.

Computed columns are formulas over the row (`agreed - paid`,
`ROUND(percentage, 1)`, `IF(marks > 40, "pass", "fail")`). The evaluator
parses with `ast` and walks a whitelist — no attribute access, no calls
outside the function list — because a formula is data a school typed and is
treated as untrusted input. A broken formula is refused **at definition
time**, not at render time.

The seed ships 8 real reports across the spine: student roster, admission
register, fee receipts, fee agreements, exam candidates, TC register, alumni
directory, attendance records.

### What the last batch added

**Discipline** — what a student did, and what it blocks. A category → type →
record taxonomy, where a type marked `blocks_exit` and still open **stops the
transfer certificate**. That makes the third exit gate computed instead of a
tick box.

**Messaging** — the channel is configuration (which channel delivers which
event, per scope), the DND registry skips a number without failing it, and
the SMS delivery log means a campaign can report "812 sent, 3 failed, 12
skipped as DND". The gateway is an adapter we own, so a school with no
provider still gets the log and the campaign report.

**Integrations** — a named, scoped, expirable, revocable API key whose raw
value is shown once and stored hashed; signed outbound webhooks with every
delivery logged; and a **public API surface** (`/api/v1/public/v1/...`)
separate from the session-cookie path.

**Withdrawal** — the last spine stage before exit, with the same
request → workflow → apply shape as promotion.

**The outbox dispatcher** — the background worker that retries events whose
inline delivery failed, with a backoff. Inline dispatch covers the critical
path; this makes the outbox honest.

**More reports** — the catalogue is now 11 definitions across the spine,
including discipline records, withdrawals and the SMS log.

### What the final batch added

**Academics** — the academic record of a student, built from the tenant's
**grade scale** (scale → band → percentage range, with a pass mark). The pass
mark is configuration, so one school passes at 33%, another at 40%, and a
programme can carry its own scale.

  * **report card** — one student, one period, every subject, with a total, a
    percentage and a grade
  * **transcript** — every mark the student ever earned, as a ledger
  * **grade scales** — the taxonomy, managed through the API

**Bulk promotion** — promotes a whole section at year end, but each student
still gets their *own* promotion, so the office can stop one of them. The bulk
run is a convenience, not a way around the workflow.

**Webhook retries** — a webhook is a call to somebody else's server, so it
fails for reasons that have nothing to do with us. Failed deliveries are
retried with their own backoff, and the delivery row carries the attempt
count.

**The onboarding gate** (`scripts/onboarding_gate.py`) — CONTEXT.md §9 lists
the exit checks before a second campus may be onboarded. This turns that list
into something a person can run: tenant-scope coverage and indexing, route
manifest coverage, the RLS backstop, context resolution, and module grants.
It never crashes — a check that cannot run reports itself as failed with the
reason.

### The exit gate, in full
A transfer certificate is issued only when all three gates pass:

| Gate | Decided by | How |
|---|---|---|
| **dues** | the fee ledger | recomputed at issue time — never a stored tick |
| **documents** | the clearance office | confirmed by hand, with who and when |
| **conduct** | the discipline record | recomputed at issue time — never a stored tick |

Dues and conduct are **system-computed**: `set_clearance` refuses them, so
there is no way to tick past the check that matters. This is where we are
strictly better than the incumbent, which issues a transfer certificate by
writing a row.

### Next, in order
- [ ] **SMS provider adapter** — the delivery log, DND and campaigns ship; a real provider adapter is the remaining piece.
- [ ] **Report definitions for every module** — the catalogue is at 17; each module still needs its definitions seeded.
- [ ] **Public API docs** — OpenAPI + a worked integration example.
- [ ] **Second-campus dry run** — run the onboarding gate against a real second tenant, then onboard it.
- [ ] **Parent/student portal surfaces** — the app clients for the academic surfaces we now have.
- [ ] **Timetable and exam-window generation** — reuse the period grid for exam sessions.

### Non-negotiable for every one of them
1. `institution_id` on every new table, from day one.
2. Every read through `scope_select`; every write through `stamp_instance`.
3. Every route guarded; every mutation audited.
4. Every approval on the WorkflowEngine — no bespoke approve endpoints.
5. Every number from DocumentSeries — no ad-hoc counters.
6. Every cross-module effect through the Outbox — no direct cross-module calls.
7. Every tenant-specific value through `institution_settings` — no literals in code.
8. Tenant-local time only (`app/core/time.py`).
9. Capability gates, never role names.
10. Every report is a definition — never a hand-written page.
11. Every computed gate is recomputed at decision time — never a stored tick.
12. Every threshold (pass mark, band, prefix, period) is configuration — never a constant.

### Note on the two event systems
`app/core/events.py` is the pre-existing **in-process, fire-and-forget** bus used for session and attendance lifecycle events on the hot path. `app/core/outbox.py` is the **durable** bus used for cross-module effects on the spine. They are deliberately separate: one is fast and lossy by design, the other is atomic and must not lose an effect.

---

## 13. The "no external dependency" commitment

The spine must run end to end inside our platform. Current external dependencies, and their replacements:

| External today | Used for | Replacement |
|---|---|---|
| **Firebase Identity Toolkit** (39 files) | Auth for board, faculty, student, parent | Our own identity service: we already issue API keys and JWTs and manage sessions. Firebase becomes optional. |
| **Firebase Cloud Messaging** | Push to phones | Our **existing WebSocket backbone** already delivers live attendance. Push over our own socket, with FCM as an optional adapter for phones that are backgrounded. |
| **WhatsApp (Meta Graph API)** | Parent communication | Our own notification delivery; WhatsApp stays an optional adapter. |
| **Cloudflare R2 / S3** | Resource and media storage | Our own storage service (local/S3-compatible, tenant-scoped). |
| **SMTP** | Email | Our own mail queue on the notification channel. |
| **Sentry / OTel / Prometheus** | Observability | Keep — infrastructure, not a product dependency. |

**Sequencing:** this is a deliberate programme, not a refactor. Start with **notifications** (we own the model and the delivery log already), then **storage**, then **identity**. Identity last because it touches every client.

**Why it matters commercially:** a school that installs our platform on its own server — or refuses to send student data to a third party — can. For a school that already distrusts cloud software because a third party holds its fee ledger, this is decisive.

---

## 14. One-paragraph summary

A student enters as an enquiry and leaves as an alumni record, and the platform carries them the whole way: application number → admission number → seat → fee agreement → onboarding checklist → daily attendance and syllabus progress → exams and report card → promotion → transfer certificate with dues, documents and conduct actually cleared → alumni. Every stage is a workflow instance with a capability gate and an audit trail; every number the school prints comes from one gapless numbering service; every cross-stage effect is one idempotent event; every report is a definition. No stage is served by a separate product.
