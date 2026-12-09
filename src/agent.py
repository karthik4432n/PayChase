"""PayChase core agent logic (demo).

Decides, for each invoice, what follow-up action to take today,
classifies customer replies, and verifies payment proofs.
Live version swaps the sample CSV for Sheet/Tally data and the
print statements for WhatsApp Business API calls.
"""
import csv
from datetime import date
from pathlib import Path

# Reminder schedule: days overdue -> (tone, action)
SCHEDULE = [
    (30, "escalate", "Escalate to owner with full summary"),
    (15, "final", "Send final-notice WhatsApp reminder"),
    (7, "firm", "Send firm WhatsApp reminder"),
    (3, "polite", "Send polite WhatsApp reminder"),
    (0, "friendly", "Send friendly due-date reminder"),
]


def action_for(days_overdue: int, status: str) -> tuple[str, str] | None:
    if status in ("PAID", "PROMISED"):
        return None
    for threshold, tone, action in SCHEDULE:
        if days_overdue >= threshold:
            return tone, action
    return None


def classify_reply(text: str) -> str:
    t = text.lower()
    if any(w in t for w in ("paid", "screenshot", "utr", "done payment")):
        return "PAID_CLAIM"
    if any(w in t for w in ("friday", "tomorrow", "will pay", "next week")):
        return "PROMISE"
    if any(w in t for w in ("wrong", "not received", "damaged", "short")):
        return "DISPUTE"
    return "OTHER"


def verify_proof(invoice_amount: float, proof_amount: float, utr: str) -> bool:
    """OCR would extract amount + UTR from the screenshot in production."""
    return invoice_amount == proof_amount and len(utr.strip()) >= 8


def todays_plan(today: date | None = None) -> list[dict]:
    today = today or date.today()
    path = Path(__file__).parent.parent / "data" / "sample_invoices.csv"
    plan = []
    for row in csv.DictReader(path.open()):
        due = date.fromisoformat(row["due_date"])
        overdue = (today - due).days
        act = action_for(overdue, row["status"])
        if act:
            plan.append({**row, "days_overdue": overdue,
                         "tone": act[0], "action": act[1]})
    return plan


if __name__ == "__main__":
    for item in todays_plan(date(2026, 12, 3)):
        print(f"{item['invoice_id']} {item['customer']}: "
              f"Rs {item['amount']} ({item['days_overdue']}d overdue) "
              f"-> [{item['tone']}] {item['action']}")
