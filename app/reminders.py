"""Reminder generation, reply classification, and tone templates reusing src/agent.py."""

import re
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent import action_for, classify_reply  # noqa: E402

WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def extract_promise_date(text: str, today: date | None = None) -> date:
    """Extract a promised payment date from reply text, defaulting to today + 3 days."""
    ref = today or date.today()
    lower = text.lower()

    iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if iso_match:
        try:
            return date.fromisoformat(iso_match.group(1))
        except ValueError:
            pass

    dmy_match = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b", text)
    if dmy_match:
        try:
            day, month, year = int(dmy_match.group(1)), int(dmy_match.group(2)), int(dmy_match.group(3))
            return date(year, month, day)
        except ValueError:
            pass

    if "tomorrow" in lower:
        return ref + timedelta(days=1)
    if "next week" in lower:
        return ref + timedelta(days=7)

    for name, target_wd in WEEKDAYS.items():
        if re.search(rf"\b{name}\b", lower):
            delta = (target_wd - ref.weekday()) % 7
            return ref + timedelta(days=delta if delta > 0 else 7)

    return ref + timedelta(days=3)


def format_reminder_message(
    *,
    tone: str,
    customer_name: str,
    invoice_no: str,
    amount: float,
    due_date: str,
    days_overdue: int,
) -> str:
    """Build a tone-appropriate, editable reminder message."""
    amt_str = f"Rs {amount:,.2f}".rstrip("0").rstrip(".")
    if tone == "friendly":
        return (
            f"Namaste {customer_name}, friendly reminder that invoice {invoice_no} "
            f"for {amt_str} is due on {due_date}. Please share the payment screenshot once paid."
        )
    if tone == "polite":
        return (
            f"Namaste {customer_name}, polite follow-up for invoice {invoice_no} "
            f"({amt_str}, due {due_date}, {days_overdue}d overdue). "
            f"Kindly let us know when we can expect payment."
        )
    if tone == "firm":
        return (
            f"Hello {customer_name}, invoice {invoice_no} for {amt_str} "
            f"(due {due_date}) is now {days_overdue} days overdue. "
            f"Please confirm a payment date today."
        )
    if tone == "final":
        return (
            f"Final notice to {customer_name}: invoice {invoice_no} for {amt_str} "
            f"(due {due_date}) is {days_overdue} days overdue. "
            f"Please clear this immediately to avoid a hold on new supplies."
        )
    return (
        f"Escalation alert for {customer_name}: invoice {invoice_no} for {amt_str} "
        f"(due {due_date}) is {days_overdue} days overdue and requires owner follow-up."
    )


def decide_reminder_for_invoice(
    *,
    status: str,
    due_date: str,
    promised_date: str | None,
    today: date,
) -> tuple[str, int] | None:
    """Return (tone, days_overdue) if an invoice should get a reminder today, else None."""
    if status in ("PAID", "DISPUTED"):
        return None

    effective_status = status
    if status == "PROMISED":
        if not promised_date:
            return None
        if today <= date.fromisoformat(promised_date):
            return None
        effective_status = "PENDING"

    days_overdue = (today - date.fromisoformat(due_date)).days
    action = action_for(days_overdue, effective_status)
    if action is None:
        return None
    tone, _description = action
    return tone, days_overdue
