"""PayChase FastAPI application."""

import csv
import io
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from app.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_token,
    get_admin_password,
    require_auth,
    verify_password,
    verify_session_token,
)
from app.db import db_session, init_db
from app.reminders import (
    classify_reply,
    decide_reminder_for_invoice,
    extract_promise_date,
    format_reminder_message,
)
from app.schemas import (
    VALID_REMINDER_STATES,
    VALID_STATUSES,
    CustomerCreate,
    CustomerOut,
    InboundMessageCreate,
    InvoiceCreate,
    InvoiceOut,
    InvoiceStatusUpdate,
    LoginRequest,
    ReminderMessageUpdate,
    ReminderOut,
    normalize_phone,
)

REQUIRED_CSV_COLUMNS = ("invoice_no", "customer_name", "phone", "amount", "due_date")
MAX_CSV_BYTES = 5 * 1024 * 1024  # 5 MB upload cap
STATIC_DIR = Path(__file__).resolve().parent / "static"
DASHBOARD_HTML = STATIC_DIR / "dashboard.html"
LOGIN_HTML = STATIC_DIR / "login.html"

SETUP_WARNING_HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PayChase — Setup Required</title>
<style>body{font-family:system-ui,sans-serif;background:#f3f4f6;color:#1e2227;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:20px}
.box{max-width:460px;background:#fff;border:1px solid #dce0e5;border-radius:14px;padding:28px;box-shadow:0 6px 24px rgba(0,0,0,.07)}
h1{margin:0 0 8px;font-size:22px;color:#a33b35}code{background:#f3f4f6;padding:2px 6px;border-radius:5px}</style></head>
<body><div class="box"><h1>Setup Required</h1>
<p><code>ADMIN_PASSWORD</code> is not set. Add it to your <code>.env</code> file (or hosting environment variables) and restart PayChase before signing in.</p>
</div></body></html>"""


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


@app.get("/login")
def login_page():
    """Serve owner login page or setup warning if ADMIN_PASSWORD is unset."""
    if not get_admin_password():
        return HTMLResponse(SETUP_WARNING_HTML, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    return FileResponse(LOGIN_HTML, media_type="text/html")


@app.post("/login")
def login(payload: LoginRequest, response: Response):
    """Authenticate owner and set HttpOnly session cookie."""
    configured = get_admin_password()
    if not configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ADMIN_PASSWORD is not configured",
        )
    if not verify_password(payload.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password",
        )
    token = create_session_token(configured)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )
    return {"status": "ok"}


@app.post("/logout")
def logout(response: Response):
    """Clear owner session cookie."""
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"status": "ok"}


@app.get("/app")
def dashboard_app(request: Request):
    """Serve the PayChase MVP dashboard UI (requires authenticated session)."""
    password = get_admin_password()
    if not password:
        return HTMLResponse(SETUP_WARNING_HTML, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not verify_session_token(token, password):
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    return FileResponse(DASHBOARD_HTML, media_type="text/html")


@app.post("/customers", response_model=CustomerOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_auth)])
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


@app.get("/customers", response_model=list[CustomerOut], dependencies=[Depends(require_auth)])
def list_customers():
    """List all customers."""
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, name, phone, created_at FROM customers ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/invoices", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_auth)])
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


@app.get("/invoices", response_model=list[InvoiceOut], dependencies=[Depends(require_auth)])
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
                status_code=422,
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


@app.patch("/invoices/{invoice_id}/status", response_model=InvoiceOut, dependencies=[Depends(require_auth)])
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


@app.post("/invoices/import-csv", dependencies=[Depends(require_auth)])
async def import_invoices_csv(file: UploadFile = File(...)):
    """Import invoices from CSV, returning imported, skipped duplicates, and row-level errors."""
    raw_bytes = await file.read(MAX_CSV_BYTES + 1)
    if len(raw_bytes) > MAX_CSV_BYTES:
        raise HTTPException(
            status_code=413,
            detail="CSV file exceeds 5 MB limit",
        )
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=422,
            detail="CSV file must be UTF-8 encoded",
        )

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(
            status_code=422,
            detail="CSV file is empty or missing header row",
        )

    normalized_headers = [h.strip() for h in reader.fieldnames if h is not None]
    missing = [col for col in REQUIRED_CSV_COLUMNS if col not in normalized_headers]
    if missing:
        raise HTTPException(
            status_code=422,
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


@app.get("/dashboard/summary", dependencies=[Depends(require_auth)])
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


@app.post("/reminders/generate", dependencies=[Depends(require_auth)])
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


@app.get("/reminders", response_model=list[ReminderOut], dependencies=[Depends(require_auth)])
def list_reminders(state: str | None = Query(default=None)):
    """List reminders, optionally filtered by state."""
    if state is not None and state not in VALID_REMINDER_STATES:
        raise HTTPException(
            status_code=422,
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


@app.patch("/reminders/{reminder_id}", response_model=ReminderOut, dependencies=[Depends(require_auth)])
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


@app.post("/reminders/{reminder_id}/approve", response_model=ReminderOut, dependencies=[Depends(require_auth)])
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


@app.post("/reminders/{reminder_id}/skip", response_model=ReminderOut, dependencies=[Depends(require_auth)])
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


@app.post("/messages/inbound", dependencies=[Depends(require_auth)])
def log_inbound_reply(
    payload: InboundMessageCreate,
    as_of: date | None = Query(default=None),
):
    """Log a customer reply, classify it via src/agent.py, and update their latest open invoice."""
    today = as_of or date.today()
    intent = classify_reply(payload.text)

    with db_session() as conn:
        cust = conn.execute(
            "SELECT id, name, phone FROM customers WHERE phone = ?",
            (payload.phone,),
        ).fetchone()
        if cust is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No customer found with phone {payload.phone}",
            )

        msg_cur = conn.execute(
            "INSERT INTO messages (customer_id, direction, body) VALUES (?, 'INBOUND', ?)",
            (cust["id"], payload.text),
        )

        inv = conn.execute(
            """
            SELECT id, invoice_no, status
            FROM invoices
            WHERE customer_id = ? AND status != 'PAID'
            ORDER BY due_date ASC, id DESC
            LIMIT 1
            """,
            (cust["id"],),
        ).fetchone()

        updated_invoice = None
        if inv is not None:
            if intent == "PAID_CLAIM":
                conn.execute(
                    "UPDATE invoices SET status = 'ESCALATED', promised_date = NULL WHERE id = ?",
                    (inv["id"],),
                )
                log_activity(
                    conn,
                    "inbound_paid_claim",
                    f"{cust['name']} ({inv['invoice_no']}) claimed paid — flagged for owner review",
                )
            elif intent == "PROMISE":
                promised = extract_promise_date(payload.text, today=today).isoformat()
                conn.execute(
                    "UPDATE invoices SET status = 'PROMISED', promised_date = ? WHERE id = ?",
                    (promised, inv["id"]),
                )
                log_activity(
                    conn,
                    "inbound_promise",
                    f"{cust['name']} ({inv['invoice_no']}) promised payment by {promised}",
                )
            elif intent == "DISPUTE":
                conn.execute(
                    "UPDATE invoices SET status = 'DISPUTED', promised_date = NULL WHERE id = ?",
                    (inv["id"],),
                )
                log_activity(
                    conn,
                    "inbound_dispute",
                    f"{cust['name']} ({inv['invoice_no']}) raised dispute: {payload.text[:120]}",
                )
            else:
                log_activity(
                    conn,
                    "inbound_reply",
                    f"{cust['name']} ({inv['invoice_no']}) replied: {payload.text[:120]}",
                )
            updated_invoice = _fetch_invoice(conn, inv["id"])
        else:
            log_activity(
                conn,
                "inbound_reply",
                f"{cust['name']} replied (no open invoice): {payload.text[:120]}",
            )

    return {
        "message_id": msg_cur.lastrowid,
        "customer_id": cust["id"],
        "customer_name": cust["name"],
        "phone": cust["phone"],
        "classification": intent,
        "invoice": updated_invoice,
    }


@app.get("/messages", dependencies=[Depends(require_auth)])
def list_messages(
    direction: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
):
    """List recent messages (optionally filtered by direction INBOUND/OUTBOUND)."""
    clauses = []
    params: list = []
    if direction:
        if direction not in ("INBOUND", "OUTBOUND"):
            raise HTTPException(
                status_code=422,
                detail="direction must be INBOUND or OUTBOUND",
            )
        clauses.append("m.direction = ?")
        params.append(direction)
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT m.id, m.customer_id, c.name AS customer_name, c.phone AS customer_phone,
                   m.direction, m.body, m.created_at
            FROM messages m
            JOIN customers c ON c.id = m.customer_id
            {where_sql}
            ORDER BY m.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/activity", dependencies=[Depends(require_auth)])
def list_activity():
    """Return the most recent 50 activity_log entries."""
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, event, detail, created_at FROM activity_log ORDER BY id DESC LIMIT 50"
        ).fetchall()
    return [dict(r) for r in rows]
