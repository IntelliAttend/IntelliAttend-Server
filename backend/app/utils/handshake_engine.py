"""
Handshake Engine - Deterministic Offline Verification Utility.
Implements HMAC-SHA256 base36 truncation for high-entropy alphanumeric codes.
Used for both Online Substitution and Offline Flight-Mode ignition.
"""

import hashlib
import hmac
import string

class HandshakeEngine:
    # 36 characters (0-9 + A-Z)
    ALPHABET = string.digits + string.ascii_uppercase

    @staticmethod
    def generate_ignition_code(room_secret: str, date_str: str, slot_id: str) -> str:
        """
        Generates a 6-digit alphanumeric code derived from a room secret and session context.
        
        Algorithm:
        1. Compose message: "date_str|slot_id"
        2. HMAC-SHA256(room_secret, message)
        3. Convert first 8 bytes of digest to integer
        4. Base36 encode the integer modulo 36^6 to get a fixed-length code.
        """
        # 1. Message Composition
        message = f"{date_str}|{slot_id}".lower().encode("utf-8")
        
        # 2. HMAC Calculation (Normalization of secret)
        key = room_secret.strip().lower().encode("utf-8")
        digest = hmac.new(key, message, hashlib.sha256).digest()
        
        # 3. Truncation & Integer Conversion
        # Use the first 8 bytes (64 bits) for high entropy
        val = int.from_bytes(digest[:8], byteorder="big")
        
        # 4. Base36 Truncation (6 digits)
        # We need 6 digits, which covers 36^6 = 2,176,782,336 combinations
        limit = len(HandshakeEngine.ALPHABET) ** 6
        modulo_val = val % limit
        
        result = []
        temp = modulo_val
        for _ in range(6):
            result.append(HandshakeEngine.ALPHABET[temp % 36])
            temp //= 36
            
        # Return reversed to match traditional MSB order from modulo division
        return "".join(reversed(result))

    @staticmethod
    def verify_code(input_code: str, room_secret: str, date_str: str, slot_id: str) -> bool:
        """
        Verify an input code against the expected deterministic hash.
        """
        if not input_code or len(input_code) != 6:
            return False
            
        expected = HandshakeEngine.generate_ignition_code(room_secret, date_str, slot_id)
        
        # Case-insensitive alphanumeric comparison
        return input_code.strip().upper() == expected.upper()
