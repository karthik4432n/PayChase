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


class TestApiCrudAndImport(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_api.db"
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

    def test_customer_crud_and_phone_normalization(self):
        r1 = self.client.post("/customers", json={"name": "Sharma Traders", "phone": "98765 43210"})
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.json()["phone"], "+919876543210")

        r2 = self.client.post("/customers", json={"name": "Patel Co", "phone": "09123456789"})
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(r2.json()["phone"], "+919123456789")

        # Duplicate normalized phone -> 409
        dup = self.client.post("/customers", json={"name": "Dup", "phone": "+91-9876543210"})
        self.assertEqual(dup.status_code, 409)

        # Invalid phones -> 422
        for bad in ("12345", "5123456789", "not-a-phone"):
            resp = self.client.post("/customers", json={"name": "Bad", "phone": bad})
            self.assertEqual(resp.status_code, 422, f"Expected 422 for {bad}")

        listed = self.client.get("/customers")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()), 2)

    def test_invoice_crud_validation_and_status_updates(self):
        cust = self.client.post(
            "/customers", json={"name": "Rao Enterprises", "phone": "9811122233"}
        ).json()
        due_past = (date.today() - timedelta(days=5)).isoformat()
        due_future = (date.today() + timedelta(days=5)).isoformat()

        # Create valid invoice
        inv_resp = self.client.post(
            "/invoices",
            json={
                "invoice_no": "INV-2001",
                "customer_id": cust["id"],
                "amount": 25000,
                "due_date": due_past,
            },
        )
        self.assertEqual(inv_resp.status_code, 201)
        inv = inv_resp.json()
        self.assertEqual(inv["status"], "PENDING")

        # Duplicate invoice_no -> 409
        dup_inv = self.client.post(
            "/invoices",
            json={
                "invoice_no": "INV-2001",
                "customer_id": cust["id"],
                "amount": 1000,
                "due_date": due_future,
            },
        )
        self.assertEqual(dup_inv.status_code, 409)

        # Invalid amount / date / missing customer
        self.assertEqual(
            self.client.post(
                "/invoices",
                json={"invoice_no": "INV-2002", "customer_id": cust["id"], "amount": 0, "due_date": due_future},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/invoices",
                json={"invoice_no": "INV-2002", "customer_id": cust["id"], "amount": 100, "due_date": "31-12-2026"},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/invoices",
                json={"invoice_no": "INV-2002", "customer_id": 9999, "amount": 100, "due_date": due_future},
            ).status_code,
            404,
        )

        # PROMISED requires promised_date
        bad_promise = self.client.patch(
            f"/invoices/{inv['id']}/status", json={"status": "PROMISED"}
        )
        self.assertEqual(bad_promise.status_code, 422)

        ok_promise = self.client.patch(
            f"/invoices/{inv['id']}/status",
            json={"status": "PROMISED", "promised_date": due_future},
        )
        self.assertEqual(ok_promise.status_code, 200)
        self.assertEqual(ok_promise.json()["status"], "PROMISED")
        self.assertEqual(ok_promise.json()["promised_date"], due_future)

        # Transition to PAID clears promised_date
        paid = self.client.patch(
            f"/invoices/{inv['id']}/status", json={"status": "PAID"}
        )
        self.assertEqual(paid.status_code, 200)
        self.assertEqual(paid.json()["status"], "PAID")
        self.assertIsNone(paid.json()["promised_date"])

        # Activity log recorded customer_created, invoice_created, and 2 status updates
        with db_session(self.db_path) as conn:
            events = [
                r["event"]
                for r in conn.execute("SELECT event FROM activity_log ORDER BY id").fetchall()
            ]
        self.assertEqual(
            events,
            [
                "customer_created",
                "invoice_created",
                "invoice_status_updated",
                "invoice_status_updated",
            ],
        )

    def test_csv_import_handles_valid_duplicates_and_errors(self):
        # Pre-seed one invoice to test DB duplicate skipping
        cust = self.client.post(
            "/customers", json={"name": "Existing Co", "phone": "9822233344"}
        ).json()
        self.client.post(
            "/invoices",
            json={
                "invoice_no": "INV-3001",
                "customer_id": cust["id"],
                "amount": 5000,
                "due_date": "2026-12-01",
            },
        )

        csv_content = "\n".join(
            [
                "invoice_no,customer_name,phone,amount,due_date",
                "INV-3001,Existing Co,9822233344,5000,2026-12-01",
                "INV-3002,Alpha Store,9833344455,12000,2026-12-10",
                "INV-3002,Alpha Store,9833344455,12000,2026-12-10",
                "INV-3003,Bad Phone Co,12345,1000,2026-12-10",
                "INV-3004,Bad Amount Co,9844455566,-50,2026-12-10",
                "INV-3005,Bad Date Co,9855566677,3000,12/10/2026",
            ]
        )

        resp = self.client.post(
            "/invoices/import-csv",
            files={"file": ("invoices.csv", csv_content.encode("utf-8"), "text/csv")},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["imported_count"], 1)
        self.assertEqual(data["skipped_count"], 2)
        self.assertEqual(data["error_count"], 3)
        self.assertEqual(data["imported"][0]["invoice_no"], "INV-3002")
        self.assertEqual(data["imported"][0]["phone"], "+919833344455")
        self.assertEqual(
            [s["invoice_no"] for s in data["skipped"]], ["INV-3001", "INV-3002"]
        )
        self.assertEqual([e["row"] for e in data["errors"]], [5, 6, 7])

        # Missing required column -> 422
        bad_headers = self.client.post(
            "/invoices/import-csv",
            files={"file": ("bad.csv", b"invoice_no,amount\nINV-1,100\n", "text/csv")},
        )
        self.assertEqual(bad_headers.status_code, 422)

    def test_dashboard_summary_and_overdue_filter(self):
        c = self.client.post(
            "/customers", json={"name": "Summary Store", "phone": "9866677788"}
        ).json()
        past_due = (date.today() - timedelta(days=4)).isoformat()
        future_due = (date.today() + timedelta(days=7)).isoformat()

        i1 = self.client.post(
            "/invoices",
            json={"invoice_no": "INV-4001", "customer_id": c["id"], "amount": 10000, "due_date": past_due},
        ).json()
        i2 = self.client.post(
            "/invoices",
            json={"invoice_no": "INV-4002", "customer_id": c["id"], "amount": 20000, "due_date": future_due},
        ).json()
        i3 = self.client.post(
            "/invoices",
            json={"invoice_no": "INV-4003", "customer_id": c["id"], "amount": 15000, "due_date": past_due},
        ).json()

        self.client.patch(
            f"/invoices/{i2['id']}/status",
            json={"status": "PROMISED", "promised_date": future_due},
        )
        self.client.patch(f"/invoices/{i3['id']}/status", json={"status": "PAID"})

        summary = self.client.get("/dashboard/summary")
        self.assertEqual(summary.status_code, 200)
        body = summary.json()
        self.assertEqual(body["total_pending_amount"], 30000.0)
        self.assertEqual(body["overdue_count"], 1)
        self.assertEqual(body["overdue_amount"], 10000.0)
        self.assertEqual(
            body["counts_by_status"],
            {"PENDING": 1, "PROMISED": 1, "PAID": 1, "DISPUTED": 0, "ESCALATED": 0},
        )

        overdue_list = self.client.get("/invoices?overdue_only=true")
        self.assertEqual(overdue_list.status_code, 200)
        self.assertEqual([x["invoice_no"] for x in overdue_list.json()], ["INV-4001"])
        self.assertEqual(i1["invoice_no"], "INV-4001")


if __name__ == "__main__":
    unittest.main()
