import cv2
import base64
import hashlib
import hmac
import time
from datetime import datetime
import numpy as np

class IATTValidator:
    def __init__(self, session_secret):
        self.session_secret = session_secret.encode('utf-8')
        self.HEADER = "IATT::"
        self.GATE1_TTL_SECONDS = 15

    def validate(self, qr_string):
        """Validates an IATT Optical Protocol string."""
        if not qr_string.startswith(self.HEADER):
            return None

        parts = qr_string.split("::")
        if len(parts) != 3:
            return None

        _, b64_payload, provided_sig = parts

        # Cryptographic Verification
        calculated_full_sig = hmac.new(
            self.session_secret, 
            b64_payload.encode('utf-8'), 
            hashlib.sha256
        ).hexdigest()
        
        expected_sig = calculated_full_sig[:16]
        is_authentic = hmac.compare_digest(expected_sig, provided_sig)
        
        # Decode Payload
        try:
            inner_bytes = base64.b64decode(b64_payload)
            inner_str = inner_bytes.decode('utf-8')
            session_id, timestamp_ms_str, nonce = inner_str.split('|')
            timestamp_ms = int(timestamp_ms_str)
        except Exception:
            return None

        # TTL Check
        current_ms = int(time.time() * 1000)
        age_seconds = (current_ms - timestamp_ms) / 1000.0
        is_fresh = 0 <= age_seconds <= self.GATE1_TTL_SECONDS

        return {
            "is_authentic": is_authentic,
            "is_fresh": is_fresh,
            "age": age_seconds,
            "session_id": session_id,
            "timestamp": timestamp_ms,
            "nonce": nonce,
            "sig_provided": provided_sig,
            "sig_expected": expected_sig
        }

def run_cam_validator(secret):
    validator = IATTValidator(secret)
    
    # Try different camera indices
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("Error: Could not open camera at index 0. Trying index 1...")
        cap = cv2.VideoCapture(1)
    
    if not cap.isOpened():
        print("CRITICAL: No camera detected. Please check permissions.")
        return

    # Use OpenCV's built-in detector
    detector = cv2.QRCodeDetector()

    print(f"IATT Camera Validator Started (Secret: {secret})")
    print("Point your camera at a SmartBoard QR code. Press 'q' to exit.")

    while True:
        ret, frame = cap.read()
        if not ret:
            print("Failed to grab frame. Exiting...")
            break

        # Pre-processing to improve detection:
        # 1. Convert to grayscale
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        
        # 2. Enhance contrast using CLAHE (Optional but helpful)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8,8))
        enhanced = clahe.apply(gray)

        # Detect and decode
        data, bbox, _ = detector.detectAndDecode(enhanced)

        # If standard detection fails, try a multi-scale approach or different thresholding
        if not data:
            # Try on original frame just in case
            data, bbox, _ = detector.detectAndDecode(frame)

        if data:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Detected QR: {data[:50]}...")
            result = validator.validate(data)
            
            # Visual feedback on frame
            color = (0, 0, 255) # Red default
            status_text = "INVALID PROTOCOL"

            if result:
                if result['is_authentic'] and result['is_fresh']:
                    color = (0, 255, 0) # Green
                    status_text = f"VERIFIED: {result['session_id']}"
                elif result['is_authentic']:
                    color = (0, 165, 255) # Orange (Stale)
                    status_text = f"STALE ({result['age']:.1f}s): {result['session_id']}"
                else:
                    status_text = "FORGED SIGNATURE"

                print(f"[{datetime.now().strftime('%H:%M:%S')}] {status_text} | Nonce: {result.get('nonce')}")

            # Draw status on the video window
            if bbox is not None and len(bbox) > 0:
                pts = bbox.reshape(-1, 2).astype(int)
                for i in range(len(pts)):
                    cv2.line(frame, tuple(pts[i]), tuple(pts[(i+1)%len(pts)]), color, 3)
            
            cv2.putText(frame, status_text, (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1, color, 2)

        cv2.imshow("IATT Protocol Validator", frame)

        if cv2.waitKey(1) & 0xFF == ord('q'):
            break

    cap.release()
    cv2.destroyAllWindows()

if __name__ == "__main__":
    SESSION_SECRET = "SUPER_HARDWARE_SECRET_999"
    run_cam_validator(SESSION_SECRET) 
