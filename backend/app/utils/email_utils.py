import logging

import mailtrap as mt

from app.core.config import settings

logger = logging.getLogger(__name__)


DEV_OVERRIDE_EMAIL = "b.b.s.r.anji@gmail.com"


async def send_otp_email(
    recipient_email: str, otp: str, subject: str = "IntelliAttend - Verification PIN"
):
    """
    Sends an OTP email using Mailtrap API.
    In development mode, redirects all emails to the developer's email.
    Free tier: ~500 emails/day.
    """
    if not settings.MAILTRAP_API_TOKEN:
        logger.warning(
            "MAILTRAP_API_TOKEN not configured. OTP %s for %s logged but not sent.",
            otp,
            recipient_email,
        )
        return False

    actual_recipient = recipient_email
    if settings.ENVIRONMENT == "development" and recipient_email != DEV_OVERRIDE_EMAIL:
        recipient_email = DEV_OVERRIDE_EMAIL
        logger.info(
            "DEV MODE: OTP email for %s redirected to %s",
            actual_recipient, recipient_email,
        )

    mail = mt.Mail(
        sender=mt.Address(
            email=settings.MAILTRAP_SENDER_EMAIL,
            name=settings.MAILTRAP_SENDER_NAME,
        ),
        to=[mt.Address(email=recipient_email)],
        subject=subject,
        html=f"""
        <html>
          <body style="font-family: 'Segoe UI', Arial, sans-serif; color: #333; line-height: 1.6;">
            <div style="max-width: 500px; margin: 40px auto; padding: 30px; border: 1px solid #e1e4e8; border-radius: 12px; box-shadow: 0 4px 6px rgba(0,0,0,0.05);">
              <div style="text-align: center; margin-bottom: 25px;">
                 <h2 style="color: #1a73e8; margin: 0; font-size: 24px;">IntelliAttend</h2>
                 <p style="color: #5f6368; font-size: 14px; margin-top: 5px;">Security Verification</p>
              </div>
              <p>Hello,</p>
              <p>Use the following 6-digit PIN to complete your verification:</p>
              <div style="text-align: center; padding: 20px; margin: 25px 0; background-color: #f1f3f4; border-radius: 8px; border: 1px dashed #dadce0;">
                <span style="font-size: 36px; font-weight: 700; letter-spacing: 8px; color: #1a73e8;">{otp}</span>
              </div>
              <p style="font-size: 13px; color: #70757a;">This PIN is valid for 10 minutes. If you didn't request this, ignore this email.</p>
              <hr style="border: 0; border-top: 1px solid #eee; margin: 25px 0;">
              <p style="font-size: 11px; color: #9aa0a6; text-align: center;">&copy; 2026 IntelliAttend Management System</p>
            </div>
          </body>
        </html>
        """,
        category="SmartBoard OTP",
    )

    client = mt.MailtrapClient(token=settings.MAILTRAP_API_TOKEN)
    try:
        response = client.send(mail)
        logger.info("OTP email sent to %s (Mailtrap status: %s)", recipient_email, response)
        return True
    except Exception as e:
        logger.error("Failed to send OTP email via Mailtrap to %s: %s", recipient_email, e)
        return False


async def send_security_alert_email(
    recipient_email: str, event_type: str, user_id: str, device_info: dict, to_admin: bool = False
):
    """
    Sends a security alert email using Mailtrap API.
    """
    if not settings.MAILTRAP_API_TOKEN:
        return False

    brand = device_info.get("brand") or device_info.get("device_brand", "Unknown")
    model = device_info.get("model") or device_info.get("device_model", "Unknown")

    title = "Administrator Security Alert" if to_admin else "Recent Security Activity"
    subject = (
        "Security Alert: Device Binding Violation"
        if not to_admin
        else f"Unauthorized Access: {user_id}"
    )

    alert_body = ""
    if to_admin:
        alert_body = f"""
        An unauthorized device interaction has been detected for user <b>{user_id}</b>.
        <br><br>
        <b>Event:</b> {event_type.replace('_', ' ')}<br>
        <b>Device:</b> {brand} {model}<br>
        <br><br>
        <i>This user is currently blocked until a manual reset in the Admin Dashboard.</i>
        """
    else:
        alert_body = f"""
        A security event occurred on your account: <b>{event_type.replace('_', ' ')}</b>.
        <br><br>
        Device: <b>{brand} {model}</b><br>
        <br><br>
        If this was not you, contact college administration immediately.
        """

    mail = mt.Mail(
        sender=mt.Address(
            email=settings.MAILTRAP_SENDER_EMAIL,
            name=settings.MAILTRAP_SENDER_NAME,
        ),
        to=[mt.Address(email=recipient_email)],
        subject=subject,
        html=f"""
        <html>
          <body style="font-family: 'Segoe UI', Arial, sans-serif; color: #333; line-height: 1.6;">
            <div style="max-width: 500px; margin: 40px auto; padding: 30px; border: 1px solid #ff4d4f; border-radius: 12px;">
              <div style="text-align: center; margin-bottom: 25px;">
                 <h2 style="color: #ff4d4f; margin: 0; font-size: 24px;">{title}</h2>
              </div>
              <p>Hello,</p>
              {alert_body}
              <hr style="border: 0; border-top: 1px solid #eee; margin: 25px 0;">
              <p style="font-size: 11px; color: #9aa0a6; text-align: center;">&copy; 2026 IntelliAttend Management System</p>
            </div>
          </body>
        </html>
        """,
        category="Security Alert",
    )

    client = mt.MailtrapClient(token=settings.MAILTRAP_API_TOKEN)
    try:
        client.send(mail)
        return True
    except Exception as e:
        logger.error("Failed to send security email via Mailtrap: %s", e)
        return False
