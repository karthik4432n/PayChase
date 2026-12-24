import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.db import db_session, init_db, seed_from_csv
from app.main import app


class TestDatabaseAndSeed(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_paychase.db"

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_schema_creation_and_constraints(self):
        init_db(self.db_path)
        with db_session(self.db_path) as conn:
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            self.assertTrue(
                {"customers", "invoices", "reminders", "messages", "activity_log"}.issubset(
                    tables
                )
            )

            # Verify defaults and unique constraints
            conn.execute(
                "INSERT INTO customers (name, phone) VALUES (?, ?)",
                ("Test Co", "9999999999"),
            )
            cust_id = conn.execute(
                "SELECT id FROM customers WHERE phone = ?", ("9999999999",)
            ).fetchone()["id"]

            conn.execute(
                "INSERT INTO invoices (invoice_no, customer_id, amount, due_date) VALUES (?, ?, ?, ?)",
                ("INV-9001", cust_id, 1500.0, "2026-12-31"),
            )
            inv = conn.execute(
                "SELECT id, status FROM invoices WHERE invoice_no = ?", ("INV-9001",)
            ).fetchone()
            self.assertEqual(inv["status"], "PENDING")

            conn.execute(
                "INSERT INTO reminders (invoice_id, tone, message) VALUES (?, ?, ?)",
                (inv["id"], "friendly", "Please pay"),
            )
            rem = conn.execute(
                "SELECT state FROM reminders WHERE invoice_id = ?", (inv["id"],)
            ).fetchone()
            self.assertEqual(rem["state"], "PENDING_APPROVAL")

            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO customers (name, phone) VALUES (?, ?)",
                    ("Dup Co", "9999999999"),
                )

            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO invoices (invoice_no, customer_id, amount, due_date) VALUES (?, ?, ?, ?)",
                    ("INV-9001", cust_id, 2000.0, "2026-12-31"),
                )

            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO invoices (invoice_no, customer_id, amount, due_date) VALUES (?, ?, ?, ?)",
                    ("INV-9002", 999999, 2000.0, "2026-12-31"),
                )

    def test_seed_from_sample_csv_is_idempotent(self):
        first = seed_from_csv(db_path=self.db_path)
        self.assertEqual(first["customers_added"], 5)
        self.assertEqual(first["invoices_added"], 5)

        second = seed_from_csv(db_path=self.db_path)
        self.assertEqual(second["customers_added"], 0)
        self.assertEqual(second["invoices_added"], 0)

        with db_session(self.db_path) as conn:
            cust_count = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
            inv_count = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
            log_count = conn.execute(
                "SELECT COUNT(*) FROM activity_log WHERE event = 'seed'"
            ).fetchone()[0]
            self.assertEqual(cust_count, 5)
            self.assertEqual(inv_count, 5)
            self.assertEqual(log_count, 1)

    def test_health_endpoint(self):
        prev = os.environ.get("PAYCHASE_DB")
        prev_pw = os.environ.get("ADMIN_PASSWORD")
        os.environ["PAYCHASE_DB"] = str(self.db_path)
        os.environ["ADMIN_PASSWORD"] = "test-secret"
        try:
            with TestClient(app) as client:
                resp = client.get("/health")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.json(), {"status": "ok", "db": "ok"})

                login_resp = client.post("/login", json={"password": "test-secret"})
                self.assertEqual(login_resp.status_code, 200)

                ui = client.get("/app")
                self.assertEqual(ui.status_code, 200)
                self.assertIn("text/html", ui.headers["content-type"])
                self.assertIn("PayChase", ui.text)
                self.assertIn("/dashboard/summary", ui.text)
        finally:
            if prev is None:
                os.environ.pop("PAYCHASE_DB", None)
            else:
                os.environ["PAYCHASE_DB"] = prev
            if prev_pw is None:
                os.environ.pop("ADMIN_PASSWORD", None)
            else:
                os.environ["ADMIN_PASSWORD"] = prev_pw


if __name__ == "__main__":
    unittest.main()
