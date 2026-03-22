# Architecture Change Request: Authentication & Identity Service

**Author:** Lead Backend Architect  
**Project:** IntelliAttend Ecosystem  
**Status:** Implementation Phase

## 1. Current Security Vulnerabilities (The "As-Is" State)

The current authentication flow contains three critical architectural flaws that compromise the Zero-Trust mandate of the IntelliAttend ecosystem:

### Vulnerability A: Client-Side Role Trust (Critical)
*   **The Flaw:** The `LoginRequest` schema allows the mobile client to explicitly declare its own role (`"role": "student"`).
*   **The Risk:** This violates the fundamental security rule: **Never trust the client.** A malicious actor could intercept the request, change their role to "admin" or "faculty," and trick the server into generating a highly privileged JWT.

### Vulnerability B: Brittle Role-Guessing (High)
*   **The Flaw:** During device registration, the server relies on string manipulation (e.g., checking if an ID starts with "fac_") to determine a user's role.
*   **The Risk:** If a university uses a different faculty ID format (e.g., EMP-001 or an email prefix), the entire registration pipeline breaks. Security cannot rely on hardcoded string guessing.

### Vulnerability C: Schema Inconsistency (Medium)
*   **The Flaw:** The API expects `roll_number` for students and `id` or `faculty_id` for staff.
*   **The Risk:** This forces the server and the Flutter app to maintain complex, duplicated logic just to parse basic login requests.

---

## 2. Architectural Requirements & Fixes (The "To-Be" State)

To resolve these vulnerabilities, we are migrating to an **Endpoint-Based Authentication Strategy** with a unified payload schema.

### Fix A: Universal Payload Schema
We are deprecating the `roll_number` and `faculty_id` keys in the login and registration payloads.

*   **Requirement:** All authentication payloads will now use a single, agnostic key: `user_id`.
*   **New JSON Payload:**
    ```json
    {
      "user_id": "18XJ1A0542", 
      "password": "hashed_password_string"
    }
    ```
*   **Mobile Action:** Update the mobile app forms to send the `user_id` key regardless of whether it is the Faculty App or Student App. Delete any code sending a "role" parameter.

### Fix B: Endpoint-Based Routing (Server-Side Role Authority)
We will split the authentication logic at the API gateway layer. The URL the client hits will strictly define the context of the request.

*   **Requirement:** Create distinct authentication endpoints for each entity:
    *   `POST /api/v1/auth/student/login`
    *   `POST /api/v1/auth/faculty/login`
    *   `POST /api/v1/auth/watchman/login`
*   **Backend Action:** When a request hits `/student/login`, the server **only** queries the Students database collection. If a faculty member accidentally uses the student app, the query fails and returns a `401 Unauthorized`.

### Fix C: Secure JWT Generation
The server must be the absolute authority on what role is written into the JSON Web Token.

*   **Requirement:** The server will hardcode the "role" directly into the JWT payload based on which endpoint successfully authenticated the user.
*   **Security Win:** The mobile app no longer asks for a role; the server dictates the role. The RBAC (Role-Based Access Control) decorators on your routes are now mathematically secure.

---

## 3. Implementation Summary

By making this shift, we achieve three massive wins:

1.  **Code Deletion:** We delete all the messy "if/else" logic that tries to guess who is logging in.
2.  **API Cleanliness:** The Swagger/OpenAPI documentation becomes incredibly clear.
3.  **Enterprise Security:** We close the loophole where a student could potentially spoof their way into a faculty account.
