"""PayChase FastAPI application."""

import csv
import io
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse

from app.db import db_session, init_db
from app.reminders import decide_reminder_for_invoice, format_reminder_message
from app.schemas import (
    VALID_REMINDER_STATES,
    VALID_STATUSES,
    CustomerCreate,
    CustomerOut,
    InvoiceCreate,
    InvoiceOut,
    InvoiceStatusUpdate,
    ReminderMessageUpdate,
    ReminderOut,
    normalize_phone,
)

REQUIRED_CSV_COLUMNS = ("invoice_no", "customer_name", "phone", "amount", "due_date")
DASHBOARD_HTML = Path(__file__).resolve().parent / "static" / "dashboard.html"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="PayChase MVP", version="0.2.0", lifespan=lifespan)


def log_activity(conn: sqlite3.Connection, event: str, detail: str) -> None:
    """Insert an audit entry into activity_log."""
    conn.execute(
        "INSERT INTO activity_log (event, detail) VALUES (?, ?)",
        (event, detail),
    )


def _fetch_invoice(conn: sqlite3.Connection, invoice_id: int) -> dict | None:
    row = conn.execute(
        """
        SELECT i.id, i.invoice_no, i.customer_id, c.name AS customer_name,
               c.phone AS customer_phone, i.amount, i.due_date, i.status,
               i.promised_date, i.last_reminded_at, i.created_at
        FROM invoices i
        JOIN customers c ON c.id = i.customer_id
        WHERE i.id = ?
        """,
        (invoice_id,),
    ).fetchone()
    return dict(row) if row else None


@app.get("/health")
def health() -> dict[str, str]:
    """Verify service and SQLite database connectivity."""
    with db_session() as conn:
        conn.execute("SELECT 1").fetchone()
    return {"status": "ok", "db": "ok"}


@app.get("/app")
def dashboard_app():
    """Serve the PayChase MVP dashboard UI."""
    return FileResponse(DASHBOARD_HTML, media_type="text/html")


@app.post("/customers", response_model=CustomerOut, status_code=status.HTTP_201_CREATED)
def create_customer(payload: CustomerCreate):
    """Create a customer with a normalized +91XXXXXXXXXX phone number."""
    with db_session() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO customers (name, phone) VALUES (?, ?)",
                (payload.name, payload.phone),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Customer with phone {payload.phone} already exists",
            )
        customer_id = cur.lastrowid
        log_activity(conn, "customer_created", f"Created customer {payload.name} ({payload.phone})")
        row = conn.execute(
            "SELECT id, name, phone, created_at FROM customers WHERE id = ?",
            (customer_id,),
        ).fetchone()
    return dict(row)


@app.get("/customers", response_model=list[CustomerOut])
def list_customers():
    """List all customers."""
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, name, phone, created_at FROM customers ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/invoices", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
def create_invoice(payload: InvoiceCreate):
    """Create a new invoice for an existing customer."""
    with db_session() as conn:
        cust = conn.execute(
            "SELECT id FROM customers WHERE id = ?",
            (payload.customer_id,),
        ).fetchone()
        if cust is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Customer {payload.customer_id} not found",
            )
        try:
            cur = conn.execute(
                """
                INSERT INTO invoices (invoice_no, customer_id, amount, due_date)
                VALUES (?, ?, ?, ?)
                """,
                (
                    payload.invoice_no,
                    payload.customer_id,
                    payload.amount,
                    payload.due_date.isoformat(),
                ),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invoice {payload.invoice_no} already exists",
            )
        invoice_id = cur.lastrowid
        log_activity(
            conn,
            "invoice_created",
            f"Created invoice {payload.invoice_no} for customer_id={payload.customer_id} (amount={payload.amount})",
        )
        inv = _fetch_invoice(conn, invoice_id)
    return inv


@app.get("/invoices", response_model=list[InvoiceOut])
def list_invoices(
    status_filter: str | None = Query(default=None, alias="status"),
    overdue_only: bool = Query(default=False),
):
    """List invoices with optional status and overdue filters."""
    clauses = []
    params: list[str] = []
    if status_filter:
        if status_filter not in VALID_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid status filter. Must be one of: {', '.join(VALID_STATUSES)}",
            )
        clauses.append("i.status = ?")
        params.append(status_filter)
    if overdue_only:
        clauses.append("i.status != 'PAID' AND i.due_date < ?")
        params.append(date.today().isoformat())

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT i.id, i.invoice_no, i.customer_id, c.name AS customer_name,
                   c.phone AS customer_phone, i.amount, i.due_date, i.status,
                   i.promised_date, i.last_reminded_at, i.created_at
            FROM invoices i
            JOIN customers c ON c.id = i.customer_id
            {where_sql}
            ORDER BY i.due_date ASC, i.id DESC
            """,
            params,
        ).fetchall()
    return [dict(r) for r in rows]


@app.patch("/invoices/{invoice_id}/status", response_model=InvoiceOut)
def update_invoice_status(invoice_id: int, payload: InvoiceStatusUpdate):
    """Update an invoice status (with promised_date required for PROMISED)."""
    promised = (
        payload.promised_date.isoformat()
        if payload.status == "PROMISED" and payload.promised_date is not None
        else None
    )
    with db_session() as conn:
        existing = conn.execute(
            "SELECT id, invoice_no, status FROM invoices WHERE id = ?",
            (invoice_id,),
        ).fetchone()
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Invoice {invoice_id} not found",
            )
        conn.execute(
            "UPDATE invoices SET status = ?, promised_date = ? WHERE id = ?",
            (payload.status, promised, invoice_id),
        )
        detail = f"{existing['invoice_no']}: {existing['status']} -> {payload.status}"
        if promised:
            detail += f" (promised_date={promised})"
        log_activity(conn, "invoice_status_updated", detail)
        inv = _fetch_invoice(conn, invoice_id)
    return inv


@app.post("/invoices/import-csv")
async def import_invoices_csv(file: UploadFile = File(...)):
    """Import invoices from CSV, returning imported, skipped duplicates, and row-level errors."""
    raw_bytes = await file.read()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CSV file must be UTF-8 encoded",
        )

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CSV file is empty or missing header row",
        )

    normalized_headers = [h.strip() for h in reader.fieldnames if h is not None]
    missing = [col for col in REQUIRED_CSV_COLUMNS if col not in normalized_headers]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Missing required CSV columns: {', '.join(missing)}",
        )

    imported: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []

    with db_session() as conn:
        for row_num, raw_row in enumerate(reader, start=2):
            row = {(k.strip() if k else ""): (v.strip() if v else "") for k, v in raw_row.items()}
            inv_no = row.get("invoice_no", "")
            cust_name = row.get("customer_name", "")
            raw_phone = row.get("phone", "")
            raw_amount = row.get("amount", "")
            raw_due = row.get("due_date", "")

            row_errors: list[str] = []
            if not inv_no:
                row_errors.append("invoice_no is required")
            if not cust_name:
                row_errors.append("customer_name is required")

            phone: str | None = None
            try:
                phone = normalize_phone(raw_phone)
            except ValueError as exc:
                row_errors.append(str(exc))

            amount: float | None = None
            try:
                amount = float(raw_amount)
                if amount <= 0:
                    row_errors.append("amount must be greater than 0")
            except ValueError:
                row_errors.append("amount must be a valid number")

            due_date_iso: str | None = None
            try:
                due_date_iso = date.fromisoformat(raw_due).isoformat()
            except ValueError:
                row_errors.append("due_date must be a valid YYYY-MM-DD date")

            if row_errors:
                errors.append(
                    {
                        "row": row_num,
                        "invoice_no": inv_no or None,
                        "errors": row_errors,
                    }
                )
                continue

            dup = conn.execute(
                "SELECT id FROM invoices WHERE invoice_no = ?",
                (inv_no,),
            ).fetchone()
            if dup is not None:
                skipped.append(
                    {
                        "row": row_num,
                        "invoice_no": inv_no,
                        "reason": "Duplicate invoice_no already exists",
                    }
                )
                continue

            cust = conn.execute(
                "SELECT id FROM customers WHERE phone = ?",
                (phone,),
            ).fetchone()
            if cust is None:
                cur_c = conn.execute(
                    "INSERT INTO customers (name, phone) VALUES (?, ?)",
                    (cust_name, phone),
                )
                customer_id = cur_c.lastrowid
            else:
                customer_id = cust["id"]

            cur_i = conn.execute(
                """
                INSERT INTO invoices (invoice_no, customer_id, amount, due_date)
                VALUES (?, ?, ?, ?)
                """,
                (inv_no, customer_id, amount, due_date_iso),
            )
            imported.append(
                {
                    "row": row_num,
                    "id": cur_i.lastrowid,
                    "invoice_no": inv_no,
                    "customer_id": customer_id,
                    "phone": phone,
                    "amount": amount,
                    "due_date": due_date_iso,
                }
            )

        log_activity(
            conn,
            "csv_import",
            f"CSV import ({file.filename or 'upload'}): {len(imported)} imported, {len(skipped)} skipped, {len(errors)} errors",
        )

    return {
        "imported_count": len(imported),
        "skipped_count": len(skipped),
        "error_count": len(errors),
        "imported": imported,
        "skipped": skipped,
        "errors": errors,
    }


@app.get("/dashboard/summary")
def dashboard_summary():
    """Return pending total, counts by status, and overdue count/amount."""
    today = date.today().isoformat()
    counts_by_status = {s: 0 for s in VALID_STATUSES}

    with db_session() as conn:
        for row in conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM invoices GROUP BY status"
        ).fetchall():
            counts_by_status[row["status"]] = row["cnt"]

        pending_row = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total FROM invoices WHERE status != 'PAID'"
        ).fetchone()

        overdue_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt, COALESCE(SUM(amount), 0) AS total
            FROM invoices
            WHERE status != 'PAID' AND due_date < ?
            """,
            (today,),
        ).fetchone()

    return {
        "total_pending_amount": float(pending_row["total"]),
        "counts_by_status": counts_by_status,
        "overdue_count": int(overdue_row["cnt"]),
        "overdue_amount": float(overdue_row["total"]),
    }


def _fetch_reminder(conn: sqlite3.Connection, reminder_id: int) -> dict | None:
    row = conn.execute(
        """
        SELECT r.id, r.invoice_id, i.invoice_no, c.id AS customer_id,
               c.name AS customer_name, c.phone AS customer_phone,
               i.amount, i.due_date, r.tone, r.message, r.state,
               r.created_at, r.sent_at
        FROM reminders r
        JOIN invoices i ON i.id = r.invoice_id
        JOIN customers c ON c.id = i.customer_id
        WHERE r.id = ?
        """,
        (reminder_id,),
    ).fetchone()
    return dict(row) if row else None


@app.post("/reminders/generate")
def generate_reminders(as_of: date | None = Query(default=None)):
    """Generate PENDING_APPROVAL reminders for due invoices with daily dedup."""
    today = as_of or date.today()
    today_iso = today.isoformat()
    created: list[dict] = []
    skipped_dedup = 0

    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT i.id, i.invoice_no, i.amount, i.due_date, i.status, i.promised_date,
                   c.name AS customer_name
            FROM invoices i
            JOIN customers c ON c.id = i.customer_id
            ORDER BY i.due_date ASC, i.id ASC
            """
        ).fetchall()

        for inv in rows:
            decision = decide_reminder_for_invoice(
                status=inv["status"],
                due_date=inv["due_date"],
                promised_date=inv["promised_date"],
                today=today,
            )
            if decision is None:
                continue

            existing_today = conn.execute(
                """
                SELECT id FROM reminders
                WHERE invoice_id = ? AND date(created_at) = ?
                """,
                (inv["id"], today_iso),
            ).fetchone()
            if existing_today is not None:
                skipped_dedup += 1
                continue

            tone, days_overdue = decision
            message = format_reminder_message(
                tone=tone,
                customer_name=inv["customer_name"],
                invoice_no=inv["invoice_no"],
                amount=inv["amount"],
                due_date=inv["due_date"],
                days_overdue=days_overdue,
            )
            cur = conn.execute(
                """
                INSERT INTO reminders (invoice_id, tone, message, state, created_at)
                VALUES (?, ?, ?, 'PENDING_APPROVAL', ?)
                """,
                (inv["id"], tone, message, f"{today_iso} 09:00:00"),
            )
            rem = _fetch_reminder(conn, cur.lastrowid)
            if rem:
                created.append(rem)

        log_activity(
            conn,
            "reminders_generated",
            f"Generated {len(created)} reminders for {today_iso} (skipped_dedup={skipped_dedup})",
        )

    return {
        "generated_count": len(created),
        "skipped_dedup_count": skipped_dedup,
        "reminders": created,
    }


@app.get("/reminders", response_model=list[ReminderOut])
def list_reminders(state: str | None = Query(default=None)):
    """List reminders, optionally filtered by state."""
    if state is not None and state not in VALID_REMINDER_STATES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid reminder state. Must be one of: {', '.join(VALID_REMINDER_STATES)}",
        )
    where_sql = "WHERE r.state = ?" if state else ""
    params = (state,) if state else ()

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT r.id, r.invoice_id, i.invoice_no, c.id AS customer_id,
                   c.name AS customer_name, c.phone AS customer_phone,
                   i.amount, i.due_date, r.tone, r.message, r.state,
                   r.created_at, r.sent_at
            FROM reminders r
            JOIN invoices i ON i.id = r.invoice_id
            JOIN customers c ON c.id = i.customer_id
            {where_sql}
            ORDER BY r.id DESC
            """,
            params,
        ).fetchall()
    return [dict(r) for r in rows]


@app.patch("/reminders/{reminder_id}", response_model=ReminderOut)
def edit_reminder(reminder_id: int, payload: ReminderMessageUpdate):
    """Edit the draft message of a PENDING_APPROVAL reminder."""
    with db_session() as conn:
        existing = conn.execute(
            "SELECT id, state FROM reminders WHERE id = ?",
            (reminder_id,),
        ).fetchone()
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reminder {reminder_id} not found",
            )
        if existing["state"] != "PENDING_APPROVAL":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot edit reminder in state {existing['state']}",
            )
        conn.execute(
            "UPDATE reminders SET message = ? WHERE id = ?",
            (payload.message, reminder_id),
        )
        log_activity(conn, "reminder_edited", f"Edited reminder_id={reminder_id}")
        rem = _fetch_reminder(conn, reminder_id)
    return rem


@app.post("/reminders/{reminder_id}/approve", response_model=ReminderOut)
def approve_reminder(reminder_id: int):
    """Approve a reminder (DRY_RUN logs to messages + activity_log and updates last_reminded_at)."""
    dry_run = os.getenv("DRY_RUN", "true").strip().lower() != "false"
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    with db_session() as conn:
        row = conn.execute(
            """
            SELECT r.id, r.invoice_id, r.tone, r.message, r.state,
                   i.invoice_no, i.customer_id, c.name AS customer_name, c.phone AS customer_phone
            FROM reminders r
            JOIN invoices i ON i.id = r.invoice_id
            JOIN customers c ON c.id = i.customer_id
            WHERE r.id = ?
            """,
            (reminder_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reminder {reminder_id} not found",
            )
        if row["state"] != "PENDING_APPROVAL":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot approve reminder in state {row['state']}",
            )

        conn.execute(
            "UPDATE reminders SET state = 'APPROVED', sent_at = ? WHERE id = ?",
            (now_iso, reminder_id),
        )
        conn.execute(
            "UPDATE invoices SET last_reminded_at = ? WHERE id = ?",
            (now_iso, row["invoice_id"]),
        )
        if dry_run:
            conn.execute(
                "INSERT INTO messages (customer_id, direction, body) VALUES (?, 'OUTBOUND', ?)",
                (row["customer_id"], f"[DRY_RUN] {row['message']}"),
            )
            log_activity(
                conn,
                "reminder_approved_dry_run",
                f"Approved reminder_id={reminder_id} for {row['invoice_no']} ({row['customer_phone']}, tone={row['tone']})",
            )
        else:
            log_activity(
                conn,
                "reminder_approved",
                f"Approved reminder_id={reminder_id} for {row['invoice_no']}",
            )

        rem = _fetch_reminder(conn, reminder_id)
    return rem


@app.post("/reminders/{reminder_id}/skip", response_model=ReminderOut)
def skip_reminder(reminder_id: int):
    """Skip a PENDING_APPROVAL reminder."""
    with db_session() as conn:
        existing = conn.execute(
            "SELECT id, invoice_id, state FROM reminders WHERE id = ?",
            (reminder_id,),
        ).fetchone()
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reminder {reminder_id} not found",
            )
        if existing["state"] != "PENDING_APPROVAL":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot skip reminder in state {existing['state']}",
            )
        conn.execute(
            "UPDATE reminders SET state = 'SKIPPED' WHERE id = ?",
            (reminder_id,),
        )
        log_activity(conn, "reminder_skipped", f"Skipped reminder_id={reminder_id}")
        rem = _fetch_reminder(conn, reminder_id)
    return rem
