import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.db import db_session, init_db
from app.main import app


class TestRemindersQueue(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_reminders.db"
        self.prev_db = os.environ.get("PAYCHASE_DB")
        self.prev_dry_run = os.environ.get("DRY_RUN")
        self.prev_pw = os.environ.get("ADMIN_PASSWORD")
        os.environ["PAYCHASE_DB"] = str(self.db_path)
        os.environ["DRY_RUN"] = "true"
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
        if self.prev_dry_run is None:
            os.environ.pop("DRY_RUN", None)
        else:
            os.environ["DRY_RUN"] = self.prev_dry_run
        if self.prev_pw is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = self.prev_pw
        self.tmp_dir.cleanup()

    def _create_customer_and_invoice(
        self, name: str, phone: str, invoice_no: str, amount: float, due_date: date
    ) -> dict:
        c = self.client.post("/customers", json={"name": name, "phone": phone}).json()
        inv = self.client.post(
            "/invoices",
            json={
                "invoice_no": invoice_no,
                "customer_id": c["id"],
                "amount": amount,
                "due_date": due_date.isoformat(),
            },
        ).json()
        return inv

    def test_generation_tones_and_skip_rules(self):
        today = date(2026, 12, 24)
        self._create_customer_and_invoice("Due Today", "9811111111", "INV-T0", 1000, today)
        self._create_customer_and_invoice("Polite Co", "9822222222", "INV-T3", 2000, today - timedelta(days=3))
        self._create_customer_and_invoice("Firm Co", "9833333333", "INV-T7", 3000, today - timedelta(days=7))
        self._create_customer_and_invoice("Final Co", "9844444444", "INV-T15", 4000, today - timedelta(days=15))
        self._create_customer_and_invoice("Escalate Co", "9855555555", "INV-T30", 5000, today - timedelta(days=30))
        self._create_customer_and_invoice("Future Co", "9866666666", "INV-FUT", 6000, today + timedelta(days=2))

        paid_inv = self._create_customer_and_invoice("Paid Co", "9877777777", "INV-PAID", 7000, today - timedelta(days=10))
        self.client.patch(f"/invoices/{paid_inv['id']}/status", json={"status": "PAID"})

        disp_inv = self._create_customer_and_invoice("Dispute Co", "9888888888", "INV-DISP", 8000, today - timedelta(days=10))
        self.client.patch(f"/invoices/{disp_inv['id']}/status", json={"status": "DISPUTED"})

        prom_future = self._create_customer_and_invoice("Promised Future", "9899999999", "INV-PF", 9000, today - timedelta(days=10))
        self.client.patch(
            f"/invoices/{prom_future['id']}/status",
            json={"status": "PROMISED", "promised_date": (today + timedelta(days=2)).isoformat()},
        )

        prom_expired = self._create_customer_and_invoice("Promised Expired", "9800000000", "INV-PE", 9500, today - timedelta(days=10))
        self.client.patch(
            f"/invoices/{prom_expired['id']}/status",
            json={"status": "PROMISED", "promised_date": (today - timedelta(days=1)).isoformat()},
        )

        gen = self.client.post(f"/reminders/generate?as_of={today.isoformat()}")
        self.assertEqual(gen.status_code, 200)
        body = gen.json()
        self.assertEqual(body["generated_count"], 6)

        tones_by_inv = {r["invoice_no"]: r["tone"] for r in body["reminders"]}
        self.assertEqual(
            tones_by_inv,
            {
                "INV-T0": "friendly",
                "INV-T3": "polite",
                "INV-T7": "firm",
                "INV-T15": "final",
                "INV-T30": "escalate",
                "INV-PE": "firm",
            },
        )
        for r in body["reminders"]:
            self.assertIn(r["customer_name"], r["message"])
            self.assertIn(r["invoice_no"], r["message"])
            self.assertIn(r["due_date"], r["message"])

        # Daily dedup: second run same day generates 0 and skips 6
        gen2 = self.client.post(f"/reminders/generate?as_of={today.isoformat()}")
        self.assertEqual(gen2.status_code, 200)
        self.assertEqual(gen2.json()["generated_count"], 0)
        self.assertEqual(gen2.json()["skipped_dedup_count"], 6)

    def test_edit_approve_dry_run_and_skip(self):
        today = date(2026, 12, 24)
        inv1 = self._create_customer_and_invoice(
            "Sharma Traders", "9812345678", "INV-5001", 42000, today - timedelta(days=6)
        )
        inv2 = self._create_customer_and_invoice(
            "Patel Distributors", "9823456789", "INV-5002", 18000, today
        )

        self.client.post(f"/reminders/generate?as_of={today.isoformat()}")
        pending = self.client.get("/reminders?state=PENDING_APPROVAL")
        self.assertEqual(pending.status_code, 200)
        items = pending.json()
        self.assertEqual(len(items), 2)

        by_inv = {r["invoice_no"]: r for r in items}
        r1 = by_inv["INV-5001"]
        r2 = by_inv["INV-5002"]
        self.assertEqual(r1["customer_phone"], "+919812345678")

        # Edit message
        edited = self.client.patch(
            f"/reminders/{r1['id']}",
            json={"message": "Custom edited reminder for INV-5001"},
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()["message"], "Custom edited reminder for INV-5001")

        # Approve dry-run
        approved = self.client.post(f"/reminders/{r1['id']}/approve")
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.json()["state"], "APPROVED")
        self.assertIsNotNone(approved.json()["sent_at"])

        # Cannot edit or approve again once APPROVED
        self.assertEqual(
            self.client.patch(f"/reminders/{r1['id']}", json={"message": "Again"}).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(f"/reminders/{r1['id']}/approve").status_code,
            409,
        )

        # Skip second reminder
        skipped = self.client.post(f"/reminders/{r2['id']}/skip")
        self.assertEqual(skipped.status_code, 200)
        self.assertEqual(skipped.json()["state"], "SKIPPED")
        self.assertEqual(
            self.client.post(f"/reminders/{r2['id']}/skip").status_code,
            409,
        )

        # Verify messages table, last_reminded_at, and activity_log
        with db_session(self.db_path) as conn:
            msg_row = conn.execute(
                "SELECT direction, body FROM messages WHERE customer_id = ?",
                (inv1["customer_id"],),
            ).fetchone()
            self.assertIsNotNone(msg_row)
            self.assertEqual(msg_row["direction"], "OUTBOUND")
            self.assertIn("Custom edited reminder for INV-5001", msg_row["body"])

            inv1_row = conn.execute(
                "SELECT last_reminded_at FROM invoices WHERE id = ?", (inv1["id"],)
            ).fetchone()
            self.assertIsNotNone(inv1_row["last_reminded_at"])

            inv2_row = conn.execute(
                "SELECT last_reminded_at FROM invoices WHERE id = ?", (inv2["id"],)
            ).fetchone()
            self.assertIsNone(inv2_row["last_reminded_at"])

            events = [
                r["event"]
                for r in conn.execute("SELECT event FROM activity_log ORDER BY id").fetchall()
            ]
            self.assertIn("reminder_edited", events)
            self.assertIn("reminder_approved_dry_run", events)
            self.assertIn("reminder_skipped", events)


if __name__ == "__main__":
    unittest.main()
