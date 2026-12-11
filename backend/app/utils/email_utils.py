import logging
import smtplib
from datetime import UTC, datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from app.core.config import settings

logger = logging.getLogger(__name__)


async def send_email(
    recipient_email: str,
    subject: str,
    html_body: str,
    *,
    text_body: str | None = None,
    from_name: str = "IntelliAttend",
) -> bool:
    """Send one HTML email via SMTP. The generic Communication-channel sender.

    Returns False (and logs) when SMTP is not configured or delivery fails;
    never raises, so callers can log the outcome like the SMS gateway does.
    ``OTP_DEBUG_EMAIL``, when set, redirects every send there (dev/staging).
    """
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
        logger.warning("SMTP credentials not configured. Email to %s not sent.", recipient_email)
        return False

    actual_recipient = settings.OTP_DEBUG_EMAIL or recipient_email
    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = f"{from_name} <{settings.SMTP_USER}>"
    message["To"] = actual_recipient
    if text_body:
        message.attach(MIMEText(text_body, "plain"))
    message.attach(MIMEText(html_body, "html"))

    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_USER, actual_recipient, message.as_string())
        logger.info("Email sent to %s (subject=%s)", actual_recipient, subject)
        return True
    except Exception as exc:
        logger.error("Failed to send email to %s: %s", recipient_email, exc)
        return False


async def send_otp_email(
    recipient_email: str, otp: str, subject: str = "IntelliAttend - Verification PIN"
):
    """
    Sends an OTP email using SMTP configuration from settings.
    If OTP_DEBUG_EMAIL is set, redirects the email there for debugging.
    """
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
        logger.warning(
            "SMTP credentials not configured. OTP %s for %s logged but not sent.",
            otp,
            recipient_email,
        )
        return False

    actual_recipient = settings.OTP_DEBUG_EMAIL or recipient_email
    if settings.OTP_DEBUG_EMAIL:
        logger.info(
            "OTP_DEBUG_EMAIL active: redirecting OTP for %s to %s (OTP=%s)",
            recipient_email,
            settings.OTP_DEBUG_EMAIL,
            otp,
        )

    message = MIMEMultipart("alternative")
    message["Subject"] = f"[DEBUG TO {recipient_email}] {subject}"
    message["From"] = f"IntelliAttend <{settings.SMTP_USER}>"
    message["To"] = actual_recipient

    # Professional HTML email content
    html = f"""
    <html>
      <body style="font-family: 'Segoe UI', Arial, sans-serif; color: #333; line-height: 1.6;">
        <div style="max-width: 500px; margin: 40px auto; padding: 30px; border: 1px solid #e1e4e8; border-radius: 12px; box-shadow: 0 4px 6px rgba(0,0,0,0.05);">
          <div style="text-align: center; margin-bottom: 25px;">
             <h2 style="color: #1a73e8; margin: 0; font-size: 24px;">IntelliAttend</h2>
             <p style="color: #5f6368; font-size: 14px; margin-top: 5px;">Security Verification</p>
          </div>
          <p>Hello,</p>
          <p>Use the following 6-digit PIN to complete your <b>{subject.split(" - ")[-1]}</b>:</p>
          <div style="text-align: center; padding: 20px; margin: 25px 0; background-color: #f1f3f4; border-radius: 8px; border: 1px dashed #dadce0;">
            <span style="font-size: 36px; font-weight: 700; letter-spacing: 8px; color: #1a73e8;">{otp}</span>
          </div>
          <p style="font-size: 13px; color: #70757a;">This PIN is valid for 10 minutes and should not be shared with anyone. If you didn't request this, you can safely ignore this email.</p>
          <hr style="border: 0; border-top: 1px solid #eee; margin: 25px 0;">
          <p style="font-size: 11px; color: #9aa0a6; text-align: center;">&copy; 2026 IntelliAttend Management System</p>
        </div>
      </body>
    </html>
    """
    message.attach(MIMEText(html, "html"))

    try:
        # Connect to the server
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()  # Secure the connection
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_USER, actual_recipient, message.as_string())

        logger.info("Successfully sent OTP email to %s", actual_recipient)
        return True
    except Exception as e:
        logger.error("Failed to send OTP email to %s: %s", recipient_email, e)
        return False


async def send_security_alert_email(
    recipient_email: str, event_type: str, user_id: str, device_info: dict, to_admin: bool = False
):
    """
    Sends a security alert email on unauthorized device access.
    """
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
        return False

    message = MIMEMultipart("alternative")
    subject = (
        "⚠️ Security Alert: Device Binding Violation"
        if not to_admin
        else f"🛑 Unauthorized Access: {user_id}"
    )
    message["Subject"] = subject
    message["From"] = f"IntelliAttend Security <{settings.SMTP_USER}>"
    message["To"] = recipient_email

    brand = device_info.get("brand") or device_info.get("device_brand", "Unknown")
    model = device_info.get("model") or device_info.get("device_model", "Unknown")
    timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    # Dynamic notification content
    if to_admin:
        title = "Administrator Security Alert"
        alert_body = f"""
        An unauthorized device interaction has been detected for user <b>{user_id}</b>.
        <br><br>
        <b>Event:</b> {event_type.replace("_", " ")}<br>
        <b>Device:</b> {brand} {model}<br>
        <b>Time:</b> {timestamp}
        <br><br>
        <i>This user is currently blocked from further activity until a manual reset is performed in the Admin Dashboard.</i>
        """
    else:
        title = "Recent Security Activity"
        alert_body = f"""
        A security event occurred on your IntelliAttend account: <b>{event_type.replace("_", " ")}</b>.
        <br><br>
        A login attempt was made using an unauthorized device: <b>{brand} {model}</b> at <b>{timestamp}</b>.
        <br><br>
        If this was not you, please contact the college administration immediately to secure your account.
        """

    html = f"""
    <html>
      <body style="font-family: 'Segoe UI', Arial, sans-serif; color: #333; line-height: 1.6;">
        <div style="max-width: 500px; margin: 40px auto; padding: 30px; border: 1px solid #ff4d4f; border-radius: 12px; box-shadow: 0 4px 10px rgba(255, 77, 79, 0.1);">
          <div style="text-align: center; margin-bottom: 25px;">
             <h2 style="color: #ff4d4f; margin: 0; font-size: 24px;">{title}</h2>
          </div>
          <p>Hello,</p>
          {alert_body}
          <hr style="border: 0; border-top: 1px solid #eee; margin: 25px 0;">
          <p style="font-size: 11px; color: #9aa0a6; text-align: center;">&copy; 2026 IntelliAttend Management System | Secure Campus Infrastructure</p>
        </div>
      </body>
    </html>
    """
    message.attach(MIMEText(html, "html"))

    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_USER, recipient_email, message.as_string())
        return True
    except Exception as e:
        logger.error("Failed to send security email: %s", e)
        return False
