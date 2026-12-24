import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.db import init_db
from app.main import app


class TestInboundAndActivity(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_inbound.db"
        self.prev_db = os.environ.get("PAYCHASE_DB")
        self.prev_pw = os.environ.get("ADMIN_PASSWORD")
        os.environ["PAYCHASE_DB"] = str(self.db_path)
        os.environ["ADMIN_PASSWORD"] = "test-secret"
        init_db(self.db_path)
        self.client = TestClient(app)
        self.client.post("/login", json={"password": "test-secret"})

    def tearDown(self):
        self.client.close()
        if self.prev_db is None:
            os.environ.pop("PAYCHASE_DB", None)
        else:
            os.environ["PAYCHASE_DB"] = self.prev_db
        if self.prev_pw is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = self.prev_pw
        self.tmp_dir.cleanup()

    def _seed_one(self, name: str, phone: str, invoice_no: str) -> dict:
        c = self.client.post("/customers", json={"name": name, "phone": phone}).json()
        inv = self.client.post(
            "/invoices",
            json={
                "invoice_no": invoice_no,
                "customer_id": c["id"],
                "amount": 15000,
                "due_date": "2026-12-01",
            },
        ).json()
        return inv

    def test_inbound_reply_classifications(self):
        today = date(2026, 12, 24)  # Thursday

        # 1. PROMISE without explicit date -> +3 days
        self._seed_one("Promise Default", "9811100001", "INV-R1")
        r1 = self.client.post(
            f"/messages/inbound?as_of={today.isoformat()}",
            json={"phone": "9811100001", "text": "Sorry sir, will pay soon"},
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["classification"], "PROMISE")
        self.assertEqual(r1.json()["invoice"]["status"], "PROMISED")
        self.assertEqual(
            r1.json()["invoice"]["promised_date"],
            (today + timedelta(days=3)).isoformat(),
        )

        # 2. PROMISE with weekday ("Friday" -> 2026-12-25)
        self._seed_one("Promise Friday", "9811100002", "INV-R2")
        r2 = self.client.post(
            f"/messages/inbound?as_of={today.isoformat()}",
            json={"phone": "9811100002", "text": "Will pay on Friday"},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["classification"], "PROMISE")
        self.assertEqual(r2.json()["invoice"]["promised_date"], "2026-12-25")

        # 3. PAID_CLAIM -> flagged as ESCALATED for owner review
        self._seed_one("Paid Claim", "9811100003", "INV-R3")
        r3 = self.client.post(
            "/messages/inbound",
            json={"phone": "9811100003", "text": "Paid, here is UTR 12345678"},
        )
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.json()["classification"], "PAID_CLAIM")
        self.assertEqual(r3.json()["invoice"]["status"], "ESCALATED")

        # 4. DISPUTE -> DISPUTED
        self._seed_one("Dispute Co", "9811100004", "INV-R4")
        r4 = self.client.post(
            "/messages/inbound",
            json={"phone": "9811100004", "text": "Amount is wrong, short delivery"},
        )
        self.assertEqual(r4.status_code, 200)
        self.assertEqual(r4.json()["classification"], "DISPUTE")
        self.assertEqual(r4.json()["invoice"]["status"], "DISPUTED")

        # 5. Unknown phone -> 404
        missing = self.client.post(
            "/messages/inbound",
            json={"phone": "9899988877", "text": "Hello"},
        )
        self.assertEqual(missing.status_code, 404)

        # Verify GET /messages and GET /activity
        msgs = self.client.get("/messages?direction=INBOUND").json()
        self.assertEqual(len(msgs), 4)

        act = self.client.get("/activity")
        self.assertEqual(act.status_code, 200)
        events = [a["event"] for a in act.json()]
        self.assertIn("inbound_promise", events)
        self.assertIn("inbound_paid_claim", events)
        self.assertIn("inbound_dispute", events)


if __name__ == "__main__":
    unittest.main()
