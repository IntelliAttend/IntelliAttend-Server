import unittest
from app.utils.handshake_engine import HandshakeEngine

class TestHandshakeEngine(unittest.TestCase):
    def test_deterministic_consistency(self):
        """Verify that the same input always produces the same 6-digit code."""
        secret = "super_secret_room_key_123"
        date = "2026-04-16"
        slot = "MON_0900_CSE_A"
        
        code1 = HandshakeEngine.generate_ignition_code(secret, date, slot)
        code2 = HandshakeEngine.generate_ignition_code(secret, date, slot)
        
        self.assertEqual(len(code1), 6)
        self.assertEqual(code1, code2)
        self.assertTrue(code1.isalnum())
        
    def test_sensitivity(self):
        """Verify that a small change in input changes the entire code."""
        secret = "secret"
        date = "2026-04-16"
        slot = "MON_0900_CSE_A"
        
        code1 = HandshakeEngine.generate_ignition_code(secret, date, slot)
        
        # Change only one char in slot
        code2 = HandshakeEngine.generate_ignition_code(secret, date, "MON_1000_CSE_A")
        
        # Change only one char in secret
        code3 = HandshakeEngine.generate_ignition_code("secret1", date, slot)
        
        self.assertNotEqual(code1, code2)
        self.assertNotEqual(code1, code3)
        self.assertNotEqual(code2, code3)

    def test_verification(self):
        """Verify the check logic works regardless of case."""
        secret = "key"
        date = "2026-04-16"
        slot = "SLOT1"
        
        code = HandshakeEngine.generate_ignition_code(secret, date, slot)
        
        self.assertTrue(HandshakeEngine.verify_code(code.lower(), secret, date, slot))
        self.assertTrue(HandshakeEngine.verify_code(code.upper(), secret, date, slot))
        self.assertFalse(HandshakeEngine.verify_code("WRONG1", secret, date, slot))

if __name__ == "__main__":
    unittest.main()
