# Mobile Profile Data Enrichment Documentation

## 1. Overview
This feature ensures that whenever a student registers their device or logs into the system, the mobile application receives a complete, enriched profile. This allows the mobile app to:
- Store student details (Name, Branch, Section) locally.
- Display the current day's timetable immediately without a second API call.
- Provide a personalized UI (e.g., "Welcome, [Name]") right after registration.

## 2. Impacted Endpoints

### 2.1 Authentication & Registration (auth.py)
*   **Endpoint**: `POST /api/v1/auth/student/register/complete` (and `POST /api/v1/student/register/complete`)
*   **Description**: Final step of the OTP-based device binding flow.
*   **Addition**: Added a `profile` field containing the result of `StudentService.get_full_profile()`.

### 2.2 Student Registration (student.py)
*   **Endpoint**: `POST /api/v1/student/register/complete`
*   **Description**: Final step of the OTP-based registration flow.
*   **Addition**: Returns `profile` object upon success.

*   **Endpoint**: `POST /api/v1/student/register-device`
*   **Description**: Direct device binding for administrative or secondary registration.
*   **Addition**: Returns `profile` object upon success.

### 2.3 Login Services (auth_service.py)
*   **Methods**: `AuthService.authenticate_user` and `AuthService.authenticate_with_firebase`
*   **Change**: If the user role is `student`, the `user` field in the `TokenResponse` is now automatically enriched using `StudentService.get_full_profile()`.

## 3. Data Schema
The `profile` (or `user` in login) object follows this structure:

| Field | Type | Description |
| :--- | :--- | :--- |
| `roll_number` | `string` | Normalized student ID (lowercase). |
| `name` | `string` | Student's full name. |
| `email` | `string` | College email address. |
| `branch` | `string` | Department (e.g., CSE, ECE). |
| `year_of_study`| `string` | Current year (I, II, III, IV). |
| `profile_pic_url`| `string` | URL to student photo (Firebase Storage or fallback). |
| `section_id` | `string` | Reference to the section document. |
| `section_details`| `object` | Metadata about the student's section. |
| `today_schedule` | `array` | List of class slots for the current day. |
| `ongoing_class` | `object` | The class slot occurring at the time of request. |

## 4. Implementation Logic
The enrichment is handled by `backend/app/services/student_service.py`. It performs the following steps:
1.  **Normalization**: Converts roll numbers to lowercase to match system standards.
2.  **Document Recovery**: Fetches the base student profile from PostgreSQL.
3.  **Section Enrichment**: Joins with the `sections` collection to get classroom numbers and section names.
4.  **Timetable Aggregation**: Joins with `timetable_slots`, `subjects`, and `faculty` to build a human-readable schedule for the current day.
5.  **State Calculation**: Identifies which class is currently active based on the server's time.

## 5. Security Note
Sensitive fields like `password_hash` and `registration_otp` are explicitly excluded from the enrichment process before the data is sent to the mobile device.
