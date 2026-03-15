"""
Authentication API routes (updated to use repository-based service)
"""

from fastapi import APIRouter, Depends, Request

from app.schemas.auth_schema import (
    FirebaseLoginRequest,
    ForgotPasswordRequest,
    ForgotUsernameRequest,
    LoginRequest,
    ResetPasswordRequest,
    TokenRefreshRequest,
    TokenResponse,
    UserProfile,
    OTPVerifyRequest,
)
from app.services.admin_management_service import AdminManagementService
from app.services.auth_service import AuthService
from app.services.student_service import StudentService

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
    Step 3 & 4: Student enters roll number, backend sends magic link via Firebase Auth.
    """
    # Normalize roll number to email
    normalized_roll = roll_number.strip().lower()
    email = f"{normalized_roll}@mrcet.ac.in"

    try:
        from firebase_admin import auth

        # Generate the magic link (Email Action Link)
        # Note: This requires the Firebase Dynamic Links or a configured domain in console
        action_code_settings = auth.ActionCodeSettings(
            url=f"https://intelliattend.page.link/verify?email={email}",
            handle_code_in_app=True,
            android_package_name="com.intelliattend.app",
            android_install_app=True,
            android_minimum_version="1",
        )

        link = auth.generate_email_verification_link(email, action_code_settings)

        # In a real scenario, Firebase sends the email automatically if using
        # auth.sendEmailVerification(). But for custom "Device Registration" subject,
        # we can send the generated link via our own SMTP utility.
        from app.utils.email_utils import send_otp_email

        # Reusing the email utility but sending a link instead of OTP
        # We should create a specialized function, but for now, we'll log it.
        print(f"Generated Magic Link for {email}: {link}")

        # Sending a custom email with the link
        from app.core.config import settings
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart

        message = MIMEMultipart("alternative")
        message["Subject"] = "Verify Your Device - IntelliAttend"
        message["From"] = f"IntelliAttend <{settings.SMTP_USER}>"
        message["To"] = email

        html = f"""
        <html>
          <body style="font-family: Arial, sans-serif;">
            <h2>Device Registration</h2>
            <p>Click the link below to verify your identity and register this device:</p>
            <a href="{link}" style="padding: 10px 20px; background-color: #3498db; color: white; text-decoration: none; border-radius: 5px;">Register Device</a>
            <p>If the button doesn't work, copy and paste this URL: {link}</p>
          </body>
        </html>
        """
        message.attach(MIMEText(html, "html"))

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_USER, email, message.as_string())

        return {"success": True, "message": "Verification link sent to your college email."}

    except Exception as e:
        return {"success": False, "message": str(e)}


@router.post("/device-registration/complete")
async def complete_device_registration(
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
