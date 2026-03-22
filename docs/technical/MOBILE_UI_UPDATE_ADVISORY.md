# 📣 Technical Advisory: Frictionless Faculty ID Resolution (Mobile UI Update)

This advisory details a major server-side enhancement to the registration flow that requires an immediate minor update to the Mobile App UI logic.

---

## 1. The Change: Server-Side Email Routing
Previously, the mobile apps were expected to "know" or "predict" the email format (e.g., `roll_number@mrcet.ac.in`). 

**The Update**: The server now performs **Backend-to-DB Wiring**.
*   When a user enters an ID (e.g., `FAC03`), the server automatically looks up the pre-registered email address in our university database.
*   The server then sends the OTP to that specific email (e.g., `k_mahesh_babu@mrcet.ac.in`) and informs the app which email was used.

---

## 2. Required Action: Remove Client-Side Email Validation
The "Email address is badly formatted" error is occurring because the Mobile App is trying to validate the Faculty ID as an email address before sending it to the server.

### 📥 To the Mobile Developers:
1.  **Remove Pre-Validation**: In the `RegistrationScreen`, disable any regex or client-side check that requires the user input to look like an email (`xxx@xxx.com`).
2.  **Allow Raw IDs**: The `roll_number` field must accept raw alphanumeric strings like `FAC01`, `FAC02`, `23N31A6645`.
3.  **Trust the Server**: Simply send the raw ID string in the JSON Body to the `/initiate` endpoint. The server will handle the "Badly Formatted" check itself against our database records.

---

## 3. Expected Flow (New)
1.  **Faculty Input**: Enters `FAC03` in the ID field.
2.  **App Action**: Clicks "Register." (App sends `{"roll_number": "FAC03"}` without checking for an `@` symbol).
3.  **Server Response**: 
    ```json
    {
      "status": "success",
      "message": "A 6-digit PIN has been sent to k_mahesh_babu@mrcet.ac.in"
    }
    ```
4.  **UI Feedback**: The app should display the `message` string from the server so the user knows exactly which email to check.

---

## 4. Why This is Better
*   **Security**: We no longer expose the college email pattern in the mobile code.
*   **Flexibility**: If a faculty member changes their email in the admin portal, the mobile app works instantly without an update.
*   **UX**: Faculty members only need to remember their short ID (`FAC03`), not a long email address.

---

**Status**: Backend Live (v2.1.1)  
**Urgency**: High (Fixes 400 Bad Request / UI blocking)  
**Implementation**: Immediate  
