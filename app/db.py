"""SQLite database schema, connection helper, and CSV seeding for PayChase."""

import csv
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "paychase.db"
DEFAULT_SEED_CSV = ROOT_DIR / "data" / "sample_invoices.csv"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    phone TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no TEXT NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    amount REAL NOT NULL,
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    promised_date TEXT,
    last_reminded_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    tone TEXT NOT NULL,
    message TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'PENDING_APPROVAL',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    sent_at TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    direction TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def resolve_db_path(db_path: Path | str | None = None) -> Path:
    """Resolve database path from argument, PAYCHASE_DB env var, or default."""
    if db_path is not None:
        return Path(db_path)
    env_path = os.getenv("PAYCHASE_DB")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def get_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys, WAL mode, and busy timeout."""
    path = resolve_db_path(db_path)
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def db_session(db_path: Path | str | None = None):
    """Context manager that commits on success, rolls back on error, and closes."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | str | None = None) -> Path:
    """Create all MVP tables if they do not exist and return the DB path."""
    path = resolve_db_path(db_path)
    with db_session(path) as conn:
        conn.executescript(SCHEMA_SQL)
    return path


def seed_from_csv(
    csv_path: Path | str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, int]:
    """Load customers and invoices from a CSV file idempotently."""
    source = Path(csv_path) if csv_path is not None else DEFAULT_SEED_CSV
    if not source.exists():
        raise FileNotFoundError(f"Seed CSV not found: {source}")

    init_db(db_path)
    customers_added = 0
    invoices_added = 0

    with source.open(newline="", encoding="utf-8") as fh, db_session(db_path) as conn:
        for row in csv.DictReader(fh):
            phone = row["phone"].strip()
            name = row["customer"].strip()
            cur = conn.execute(
                "INSERT OR IGNORE INTO customers (name, phone) VALUES (?, ?)",
                (name, phone),
            )
            customers_added += cur.rowcount

            cust_row = conn.execute(
                "SELECT id FROM customers WHERE phone = ?",
                (phone,),
            ).fetchone()
            customer_id = cust_row["id"]

            inv_cur = conn.execute(
                """
                INSERT OR IGNORE INTO invoices (invoice_no, customer_id, amount, due_date, status)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    row["invoice_id"].strip(),
                    customer_id,
                    float(row["amount"]),
                    row["due_date"].strip(),
                    row["status"].strip() or "PENDING",
                ),
            )
            invoices_added += inv_cur.rowcount

        if customers_added or invoices_added:
            conn.execute(
                "INSERT INTO activity_log (event, detail) VALUES (?, ?)",
                (
                    "seed",
                    f"Seeded {customers_added} customers and {invoices_added} invoices from {source.name}",
                ),
            )

    return {"customers_added": customers_added, "invoices_added": invoices_added}
