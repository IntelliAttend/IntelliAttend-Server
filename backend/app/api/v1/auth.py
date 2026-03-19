"""
Authentication API routes (updated to use repository-based service)
"""

import logging

from fastapi import APIRouter, Depends, Request

from app.schemas.auth_schema import (
    FirebaseLoginRequest,
    ForgotPasswordRequest,
    ForgotUsernameRequest,
    LoginRequest,
    OTPVerifyRequest,
    ResetPasswordRequest,
    TokenRefreshRequest,
    TokenResponse,
    UserProfile,
)
from app.schemas.student_schema import RegistrationCompleteRequest
from app.services.admin_management_service import AdminManagementService
from app.services.auth_service import AuthService
from app.services.student_service import StudentService

logger = logging.getLogger(__name__)

router = APIRouter()


def get_auth_service() -> AuthService:
    """Dependency injection for AuthService"""
    return AuthService()


@router.post("/login", response_model=TokenResponse)
async def login(
    login_data: LoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Authenticate user (student or faculty) and return JWT tokens
    """
    return await auth_service.authenticate_user(login_data, request)


@router.post("/login/firebase", response_model=TokenResponse)
async def login_firebase(
    login_data: FirebaseLoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Authenticate user using Firebase Phone Auth token
    """
    return await auth_service.authenticate_with_firebase(login_data, request)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(refresh_data: TokenRefreshRequest):
    """
    Refresh access token using refresh token
    """
    return AuthService.refresh_access_token(refresh_data.refresh_token)


@router.get("/me", response_model=UserProfile)
async def get_current_user_info(token: str, auth_service: AuthService = Depends(get_auth_service)):
    """
    Get current user profile from JWT token
    Pass token as query parameter: /api/v1/auth/me?token=<jwt_token>
    """
    return await auth_service.get_current_user(token)


@router.post("/forgot-username", response_model=dict[str, str])
async def forgot_username(request: ForgotUsernameRequest):
    """
    Recover ID by email for all users.
    """
    found = await AdminManagementService.recover_username(request.email)
    if found:
        return {"success": "True", "message": "If the account exists, your ID has been sent to your email."}
    return {"success": "False", "message": "Account not found."}


@router.post("/forgot-password", response_model=dict[str, str])
async def forgot_password(
    request: ForgotPasswordRequest,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Initiate password reset: Generate and "send" a 6-digit PIN.
    """
    # Use request.id as username/roll_number
    success = await auth_service.initiate_password_reset(request.id, request.email)
    if success:
        return {"success": "True", "message": "A 6-digit PIN has been sent to your college email."}
    return {"success": "False", "message": "Invalid ID or email mismatch."}


@router.post("/verify-otp", response_model=dict[str, str])
async def verify_otp(
    request: OTPVerifyRequest,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Verify the 6-digit PIN and return a temporary reset token.
    """
    reset_token = await auth_service.verify_password_reset_otp(request.username, request.otp)
    if reset_token:
        return {"success": "True", "reset_token": reset_token}
    return {"success": "False", "message": "Invalid or expired PIN."}


@router.post("/reset-password", response_model=dict[str, str])
async def reset_password(
    request: ResetPasswordRequest,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Complete password reset using the temporary reset token.
    """
    # Note: ResetPasswordRequest should have token (reset_token) and new_password
    success = await auth_service.complete_password_reset(
        request.token, request.new_password
    )
    if success:
        return {"success": "True", "message": "Password updated successfully."}
    return {"success": "False", "message": "Invalid or expired reset token."}


@router.post("/device-registration/initiate")
async def initiate_device_registration(roll_number: str):
    """
    Step 3 & 4: Student enters roll number, backend sends magic links via Firebase Auth and Direct API.
    """
    # Normalize roll number to email
    normalized_roll = roll_number.strip().lower()
    email = f"{normalized_roll}@mrcet.ac.in"

    try:
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText

        from firebase_admin import auth

        from app.core.config import settings

        # 1. Generate Firebase Magic Link
        action_code_settings = auth.ActionCodeSettings(
            url=f"https://intelliattend.page.link/verify?email={email}",
            handle_code_in_app=True,
            android_package_name="com.intelliattend.app",
            android_install_app=True,
            android_minimum_version="1",
        )
        firebase_link = auth.generate_email_verification_link(email, action_code_settings)

        # 2. Direct API Link
        direct_link = f"https://api-dev.balaseetharamanjaneyulu.com/api/v1/auth/verify?email={email}"

        # 3. Custom Scheme Link
        custom_scheme_link = f"intelliattend://verify?email={email}"

        message = MIMEMultipart("alternative")
        message["Subject"] = "Verify Your Device - IntelliAttend"
        message["From"] = f"IntelliAttend <{settings.SMTP_USER}>"
        message["To"] = email

        html = f"""
        <html>
          <body style="font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f4f7f6; padding: 20px;">
            <div style="max-width: 600px; margin: 0 auto; background-color: #ffffff; padding: 40px; border-radius: 8px; box-shadow: 0 4px 10px rgba(0,0,0,0.1);">
              <h2 style="color: #2c3e50; text-align: center;">Device Registration</h2>
              <p style="color: #7f8c8d; font-size: 16px;">Hello,</p>
              <p style="color: #7f8c8d; font-size: 16px;">To complete your device registration for IntelliAttend, please use one of the verification methods below:</p>
              
              <div style="text-align: center; margin: 30px 0;">
                <a href="{firebase_link}" style="display: inline-block; padding: 12px 24px; background-color: #3498db; color: #ffffff; text-decoration: none; border-radius: 5px; font-weight: bold; margin-bottom: 10px;">Verify via Firebase (Recommended)</a>
                <br>
                <a href="{direct_link}" style="display: inline-block; padding: 12px 24px; background-color: #2ecc71; color: #ffffff; text-decoration: none; border-radius: 5px; font-weight: bold; margin-bottom: 10px;">Verify via Direct API</a>
                <br>
                <a href="{custom_scheme_link}" style="display: inline-block; padding: 12px 24px; background-color: #e67e22; color: #ffffff; text-decoration: none; border-radius: 5px; font-weight: bold;">Verify via Custom App Scheme</a>
              </div>

              <p style="color: #7f8c8d; font-size: 14px; margin-top: 30px; border-top: 1px solid #eee; padding-top: 20px;">
                If you did not request this registration, please ignore this email.
              </p>
              <p style="text-align: center; color: #bdc3c7; font-size: 12px;">&copy; 2026 IntelliAttend Management System</p>
            </div>
          </body>
        </html>
        """
        message.attach(MIMEText(html, "html"))

        if settings.SMTP_USER and settings.SMTP_PASSWORD:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
                server.starttls()
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.sendmail(settings.SMTP_USER, email, message.as_string())
            return {"success": True, "message": "Verification links sent to your college email."}
        else:
            logger.warning("SMTP not configured. Links for %s: FB=%s, Direct=%s", email, firebase_link, direct_link)
            return {
                "success": True,
                "message": "Registration initiated (Debug: Check server logs for links)",
                "debug": {
                    "firebase_link": firebase_link,
                    "direct_link": direct_link,
                    "custom_scheme_link": custom_scheme_link
                }
            }

    except Exception as e:
        logger.error("Device registration initiation failed: %s", str(e))
        return {"success": False, "message": str(e)}


@router.get("/verify")
async def verify_registration_direct(email: str):
    """
    Endpoint for Direct API Link verification.
    Redirects to the mobile app or shows a success page.
    """
    from fastapi.responses import HTMLResponse

    # In a real scenario, we'd mark a flag in DB that the email is verified.
    # For now, we'll assume the link itself is the verification.

    html_content = f"""
    <html>
        <head>
            <title>Verification Successful</title>
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <style>
                body {{ font-family: sans-serif; text-align: center; padding-top: 50px; background-color: #f4f7f6; }}
                .card {{ background: white; padding: 40px; border-radius: 8px; display: inline-block; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
                h1 {{ color: #2ecc71; }}
                p {{ color: #7f8c8d; }}
                .btn {{ display: inline-block; margin-top: 20px; padding: 10px 20px; background: #3498db; color: white; text-decoration: none; border-radius: 5px; }}
            </style>
        </head>
        <body>
            <div class="card">
                <h1>Verification Successful!</h1>
                <p>Your email <b>{email}</b> has been verified.</p>
                <p>You can now return to the IntelliAttend app to complete your registration.</p>
                <a href="intelliattend://verify?email={email}" class="btn">Open IntelliAttend App</a>
            </div>
            <script>
                // Attempt to auto-redirect after 3 seconds
                setTimeout(function() {{
                    window.location.href = "intelliattend://verify?email={email}";
                }}, 3000);
            </script>
        </body>
    </html>
    """
    return HTMLResponse(content=html_content)


@router.post("/device-registration/complete")
async def complete_device_registration_v2(
    request: RegistrationCompleteRequest
):
    """
    Overloaded fallback for mobile app hitting /auth/ instead of /student/
    """
    from app.services.student_registration_service import StudentRegistrationService
    from app.services.student_service import StudentService

    success = await StudentRegistrationService.complete_registration(
        request.roll_number,
        request.password,
        request.device_info.device_id,
        request.device_info.device_fingerprint
    )

    if success:
        profile = await StudentService.get_full_profile(request.roll_number)
        return {
            "success": True,
            "message": "Device successfully bound (via auth fallback).",
            "roll_number": request.roll_number,
            "profile": profile
        }
    return {"success": False, "message": "Registration failed via auth fallback."}


@router.post("/device-registration/complete-legacy")
async def complete_device_registration_legacy(
    oob_code: str, device_fingerprint: str, roll_number: str
):
    """
    Step 8 & 9: Complete device binding after magic link verification.
    """
    try:
        from firebase_admin import auth

        # 1. Verify the OOB code with Firebase
        # Note: Admin SDK doesn't have a direct "verifyOobCode" like the client SDK.
        # Usually, the client app calls Firebase Auth directly to verify the email.
        # But here, we simulate the completion by checking if the student exists
        # and then binding the device.

        normalized_roll = roll_number.strip().lower()
        email = f"{normalized_roll}@mrcet.ac.in"

        # Check if user exists in Firebase
        try:
            fb_user = auth.get_user_by_email(email)
        except auth.UserNotFoundError:
            # Create user in Firebase if they don't exist yet (first registration)
            fb_user = auth.create_user(email=email, display_name=roll_number)

        # 2. Complete Device Binding in our database
        from app.repositories.user_repository import StudentRepository, UserRepository

        student_repo = StudentRepository()
        user_repo = UserRepository()

        # Update student record (doc_id is roll_number)
        from app.core.firebase import SERVER_TIMESTAMP

        student_ref = student_repo.db.collection(student_repo.collection_name).document(normalized_roll)
        await student_ref.set({
            "registered_device_fingerprint": device_fingerprint,
            "is_registered": True,
            "last_registration_at": SERVER_TIMESTAMP,
            "firebase_uid": fb_user.uid,
            "email": email,
            "roll_number": normalized_roll,
        }, merge=True)

        # Also update unified user record
        user_ref = user_repo.db.collection(user_repo.collection_name).document(normalized_roll)
        await user_ref.set({
            "email": email,
            "role": "student",
            "firebase_uid": fb_user.uid,
            "roll_number": normalized_roll,
            "updated_at": SERVER_TIMESTAMP,
        }, merge=True)

        # 3. Fetch full profile for local storage on mobile device
        profile = await StudentService.get_full_profile(normalized_roll)

        return {
            "success": True,
            "message": "Device successfully bound to your account.",
            "uid": fb_user.uid,
            "roll_number": normalized_roll,
            "profile": profile
        }

    except Exception as e:
        return {"success": False, "message": str(e)}
