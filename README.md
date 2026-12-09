# PayChase — Payment Recovery Agent

> Your money, recovered on time — without you making a single follow-up call.

PayChase is an AI agent for **distributors, wholesalers and SMEs** who sell on credit. It automatically follows up overdue invoices on WhatsApp, understands customer replies, verifies payment proofs, and escalates only serious defaulters to the owner.

**Demo prototype** — sample data only. The live version connects to a real invoice sheet / Tally export and the WhatsApp Business API.

## The problem
- 50–200 invoices pending at any time; payment slips 15–45 days
- Owner/accountant spends 2–3 hours/day chasing payments
- Promises like "will pay Friday" are never recorded or followed up
- Money stuck outside = stock that cannot be bought

## How it works
1. **Tracker Agent** — reads pending invoices daily (Excel / Tally / Google Sheet)
2. **Reminder Agent** — WhatsApp reminders: due date (friendly) → +3d (polite) → +7d (firm) → +15d (final notice)
3. **Conversation Agent** — understands replies: `paid`, `will pay Friday`, `amount is wrong`, `goods not received`
4. **Verification + Escalation Agent** — OCR-checks UPI/bank screenshot (amount + UTR), marks invoice PAID; only 30+ day silent cases go to the owner with a summary

## Demo
Open `index.html` in a browser and click **Run the demo**:
reminder sent → customer promises Friday → pays → proof verified → invoice marked PAID, dashboard updates live.

## Run the agent logic
```bash
python3 -m pytest tests/ -q   # or: python3 -m unittest discover tests
python3 src/agent.py          # prints today's follow-up plan for sample data
```

## Business math (worked example)
₹20,00,000 pending → 20% recovering faster frees **₹4,00,000** cash flow and saves ~**60 staff hours/month**.
Pricing model: ₹8,000 setup + ₹3,000/month, with a 7-day free pilot on 20 invoices.

## Roadmap
- [x] Demo prototype with simulated WhatsApp flow
- [ ] Google Sheet / Tally CSV import
- [ ] WhatsApp Business API integration
- [ ] OCR payment-proof verification (amount + UTR)
- [ ] Owner daily summary + VIP do-not-remind list

## Tech
Python (agent logic) · HTML/CSS/JS (demo dashboard) · CSV sample data
