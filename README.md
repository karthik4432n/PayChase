# PayChase

> **"Payment tomorrow, sir..."**
> PayChase chases politely so you don't have to.

Every distributor, wholesaler, and SME owner knows the 4 PM headache: 50+ unpaid bills, three different notebooks of *"will pay Friday"* promises, and two hours of awkward phone calls.

PayChase turns that daily chase into a 2-minute morning routine. It watches every invoice, drafts polite-to-firm WhatsApp reminders, waits when a customer genuinely promises a date, and hands you the message with one click to send on WhatsApp.

---

## How PayChase works for your shop

1. **Morning clarity in 10 seconds** — Open Home and see three numbers that matter: **Money to collect**, **Overdue money**, and **Paid**.
2. **Import your bills in seconds** — Add customers and invoices manually, or upload a CSV export straight from Tally / Excel.
3. **Polite first, firm only when needed** — Reminders escalate naturally from Day 0 (`friendly`) → Day +3 (`polite`) → Day +7 (`firm`) → Day +15 (`final`) → Day +30 (`escalate`), and **never nag** while a customer's promise date is still active.
4. **You stay in control** — Nothing goes out behind your back. Review each draft, edit a word if you like, and hit **Send on WhatsApp** (opens `wa.me` with the message pre-filled) or **Skip**.
5. **Log customer replies in one click** — Paste *"Will pay Friday"* or *"Paid, here is UTR"* and PayChase classifies the reply, sets the promise date, or flags `PAID_CLAIM` / `DISPUTE` for your review.

---

## Screenshots

| Home Overview (Dark Theme) | Reminder Approval Queue |
| --- | --- |
| ![Home Overview](docs/screenshots/home-dark.png) | ![Reminder Queue](docs/screenshots/reminders-dark.png) |
| *3 big KPIs, one-click reminder generation, and recent activity.* | *Editable WhatsApp drafts with Send on WhatsApp, Edit, and Skip.* |

| Invoices Ledger |
| --- |
| ![Invoices Ledger](docs/screenshots/invoices-dark.png) |
| *Filterable invoice table with plain-English statuses and quick actions.* |

---

## Simple Setup

```bash
git clone https://github.com/karthik4432n/PayChase.git
cd PayChase
pip install -r requirements.txt
```

Create a `.env` file (or copy `.env.example`) and set your owner password:

```env
ADMIN_PASSWORD=your-secret-password
DRY_RUN=true
```

Load the sample invoices (optional) and start the server:

```bash
python -m app.seed
uvicorn app.main:app --port 8000
```

Open `http://127.0.0.1:8000/app` in your browser and sign in with `ADMIN_PASSWORD`.

*(The original static pitch prototype is still available at `index.html`.)*

---

## Pricing

- **7-day free pilot** on up to 20 invoices — see real recoveries before paying anything.
- **₹8,000 setup** + **₹3,000/month** after the pilot.

---

## Tech Stack

- **Backend**: Python, FastAPI, Uvicorn
- **Database**: SQLite (`paychase.db`)
- **Frontend**: Vanilla HTML / CSS / JavaScript (single-page tabbed dashboard with light/dark theme)
- **Rules Engine**: `src/agent.py` (schedule tones & reply classification)
