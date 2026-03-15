import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from app.core.config import settings

logger = logging.getLogger(__name__)

async def send_otp_email(recipient_email: str, otp: str, subject: str = "IntelliAttend - Verification PIN"):
    """
    Sends an OTP email using SMTP configuration from settings.
    """
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
        logger.warning("SMTP credentials not configured. OTP %s for %s logged but not sent.", otp, recipient_email)
        return False

    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = f"IntelliAttend <{settings.SMTP_USER}>"
    message["To"] = recipient_email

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
          <p>Use the following 6-digit PIN to complete your <b>{subject.split(' - ')[-1]}</b>:</p>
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
            server.starttls() # Secure the connection
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(settings.SMTP_USER, recipient_email, message.as_string())
        
        logger.info("Successfully sent OTP email to %s", recipient_email)
        return True
    except Exception as e:
        logger.error("Failed to send OTP email to %s: %s", recipient_email, e)
        return False
