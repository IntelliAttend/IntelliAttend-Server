import asyncio
import os
import sys
import json
import httpx
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.security import create_access_token

async def simulate_mobile_request():
    url = "http://localhost:8000/api/v1/faculty/start_session"
    email = "fac99@mrcet.ac.in"
    slot_id = "slot_bigdata_sunday_afternoon_FAC99"
    
    print(f"📱 MOBILE APP SIMULATION START")
    print(f"--------------------------------")

    # STEP 1: Generate the JWT (The token the app gets after /firebase-login)
    token_data = {
        "sub": email,
        "role": "faculty",
        "email": email,
        "id": email
    }
    jwt_token = create_access_token(token_data)
    
    # STEP 2: Prepare the HTTP Request (The "Action")
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "Content-Type": "application/json",
        "X-Device-ID": "df4d6b584916c82b" # Hardware Binding
    }
    
    payload = {
        "slot_id": slot_id
    }

    print(f"➡️ SENDING POST {url}")
    print(f"📦 PAYLOAD: {json.dumps(payload)}")
    print(f"🔐 AUTH: Bearer {jwt_token[:15]}...")

    # STEP 3: Execute Request via HTTP
    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(url, headers=headers, json=payload, timeout=10.0)
            
            print(f"\n⬅️ SERVER RESPONSE (HTTP {response.status_code})")
            
            if response.status_code == 200:
                data = response.json()
                print(f"🎯 SUCCESS!")
                print(f"🔢 OTP RECEIVED: {data.get('otp')}")
                print(f"🆔 SESSION ID: {data.get('session_id')}")
                print(f"⏳ ROTATION: {data.get('seconds_remaining')} seconds")
            else:
                print(f"❌ FAILED: {response.text}")
                
        except Exception as e:
            print(f"⚠️ CONNECTION ERROR: {str(e)}")

    print(f"--------------------------------")

if __name__ == "__main__":
    asyncio.run(simulate_mobile_request())
