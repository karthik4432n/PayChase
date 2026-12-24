"""Reminder generation and tone templates reusing src/agent.py."""

import sys
from datetime import date
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent import action_for  # noqa: E402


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
