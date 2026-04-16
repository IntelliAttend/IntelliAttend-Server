#!/usr/bin/env python3
"""
Direct SQL approach to create test session (bypasses ORM schema issues)
"""
import os
import random
import string
from datetime import datetime, timedelta

import mysql.connector

# Database connection
conn = mysql.connector.connect(
    host=os.getenv("DB_HOST", "localhost"),
    user=os.getenv("DB_USER", "intelligrade_user"),
    password=os.getenv("DB_PASSWORD", "intelligrade_secure_2025"),
    database=os.getenv("DB_NAME", "intelligrade_db"),
)

cursor = conn.cursor()


# Generate session data
def generate_session_id():
    timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    random_suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
    return f"SESS_{timestamp}_{random_suffix}"


def generate_otp():
    return "".join(random.choices(string.digits, k=6))


session_id = generate_session_id()
otp = generate_otp()
now = datetime.utcnow()
otp_expires = now + timedelta(minutes=30)

print("\n" + "=" * 60)
print("Creating test session with direct SQL...")
print("=" * 60)

try:
    # Insert session directly (using minimal required fields)
    query = """
    INSERT INTO sessions
    (session_id, otp, otp_expires_at, qr_sequence_number, qr_refresh_interval,
     start_time, duration_minutes, status, created_at, updated_at)
    VALUES
    (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """

    values = (
        session_id,
        otp,
        otp_expires,
        0,  # qr_sequence_number
        5,  # qr_refresh_interval (5 seconds)
        now,  # start_time
        60,  # duration_minutes
        "ACTIVE",  # status
        now,  # created_at
        now,  # updated_at
    )

    cursor.execute(query, values)
    conn.commit()

    print("✅ Session created successfully!")
    print("=" * 60)
    print(f"Session ID: {session_id}")
    print(f"OTP: {otp}")
    print(f"Expires: {otp_expires}")
    print("=" * 60)
    print("\n📋 TESTING INSTRUCTIONS:")
    print(f"1. Update main.js line 131 to use: '{session_id}'")
    print("2. Reload http://localhost:8080/index.html")
    print("3. Type anything in OTP field and click Verify")
    print("4. Click START SESSION")
    print("5. Watch backend terminal for encrypted tokens!")
    print("=" * 60 + "\n")

    # Save to file
    with open("/tmp/test_session.txt", "w") as f:
        f.write(f"SESSION_ID={session_id}\n")
        f.write(f"OTP={otp}\n")

    print("✅ Session info saved to /tmp/test_session.txt\n")

except Exception as e:
    print(f"❌ Error: {e}")
    import traceback

    traceback.print_exc()
finally:
    cursor.close()
    conn.close()
