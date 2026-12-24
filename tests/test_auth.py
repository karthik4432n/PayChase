import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.auth import SESSION_COOKIE_NAME
from app.db import init_db
from app.main import app


class TestAuth(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_auth.db"
        self.prev_db = os.environ.get("PAYCHASE_DB")
        self.prev_pw = os.environ.get("ADMIN_PASSWORD")
        os.environ["PAYCHASE_DB"] = str(self.db_path)
        init_db(self.db_path)
        self.client = TestClient(app)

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

    def test_unset_admin_password_blocks_with_setup_warning(self):
        os.environ["ADMIN_PASSWORD"] = ""
        self.assertEqual(self.client.get("/health").status_code, 200)

        login_page = self.client.get("/login")
        self.assertEqual(login_page.status_code, 503)
        self.assertIn("Setup Required", login_page.text)

        app_page = self.client.get("/app", follow_redirects=False)
        self.assertEqual(app_page.status_code, 503)
        self.assertIn("ADMIN_PASSWORD", app_page.text)

        api_resp = self.client.get("/customers")
        self.assertEqual(api_resp.status_code, 503)

    def test_protected_routes_login_wrong_password_and_logout(self):
        os.environ["ADMIN_PASSWORD"] = "owner-pass-123"

        # Unauthenticated requests blocked
        app_redir = self.client.get("/app", follow_redirects=False)
        self.assertEqual(app_redir.status_code, 302)
        self.assertEqual(app_redir.headers["location"], "/login")

        for path in ("/customers", "/invoices", "/dashboard/summary", "/reminders", "/activity", "/messages"):
            self.assertEqual(self.client.get(path).status_code, 401, f"Expected 401 on {path}")

        # Wrong password rejected
        bad = self.client.post("/login", json={"password": "wrong"})
        self.assertEqual(bad.status_code, 401)

        # Correct password sets HttpOnly cookie and grants access
        ok = self.client.post("/login", json={"password": "owner-pass-123"})
        self.assertEqual(ok.status_code, 200)
        set_cookie = ok.headers.get("set-cookie", "").lower()
        self.assertIn(SESSION_COOKIE_NAME, set_cookie)
        self.assertIn("httponly", set_cookie)

        self.assertEqual(self.client.get("/app").status_code, 200)
        self.assertEqual(self.client.get("/dashboard/summary").status_code, 200)

        # Logout clears cookie and blocks again
        out = self.client.post("/logout")
        self.assertEqual(out.status_code, 200)
        self.assertEqual(self.client.get("/dashboard/summary").status_code, 401)


if __name__ == "__main__":
    unittest.main()
