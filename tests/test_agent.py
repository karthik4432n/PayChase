import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from agent import action_for, classify_reply, verify_proof


class TestPayChase(unittest.TestCase):
    def test_schedule_tones(self):
        self.assertEqual(action_for(0, "PENDING")[0], "friendly")
        self.assertEqual(action_for(4, "PENDING")[0], "polite")
        self.assertEqual(action_for(9, "PENDING")[0], "firm")
        self.assertEqual(action_for(35, "PENDING")[0], "escalate")

    def test_paid_and_promised_are_left_alone(self):
        self.assertIsNone(action_for(40, "PAID"))
        self.assertIsNone(action_for(40, "PROMISED"))

    def test_reply_classification(self):
        self.assertEqual(classify_reply("Paid, here is screenshot"), "PAID_CLAIM")
        self.assertEqual(classify_reply("Will pay on Friday"), "PROMISE")
        self.assertEqual(classify_reply("Amount is wrong"), "DISPUTE")

    def test_proof_verification(self):
        self.assertTrue(verify_proof(42000, 42000, "UTR12345678"))
        self.assertFalse(verify_proof(42000, 40000, "UTR12345678"))
        self.assertFalse(verify_proof(42000, 42000, "short"))


if __name__ == "__main__":
    unittest.main()
