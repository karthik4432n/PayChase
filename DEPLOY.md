# Deploying PayChase MVP

## 1. Deploy on Render (Single Web Service)

1. Push your repository to GitHub.
2. In Render, click **New + → Web Service** and connect the repository.
3. Configure build & start commands:
   - **Runtime**: Python 3
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path**: `/health`

## 2. Environment Variables

Set these in the Render **Environment** tab:

| Variable | Required | Example / Notes |
| --- | --- | --- |
| `ADMIN_PASSWORD` | **Yes** | Strong owner password for `/login` and API auth. If unset, `/app` shows a setup warning. |
| `SESSION_SECRET` | Recommended | Random 32+ char string used to salt session cookies. |
| `PAYCHASE_DB` | Recommended | `/var/data/paychase.db` (pointing to your persistent disk). |
| `DRY_RUN` | Optional | `true` (default) for manual `wa.me` send mode. |
| `WHATSAPP_TOKEN` | Future | Meta WhatsApp Cloud API permanent/system-user token. |
| `WHATSAPP_PHONE_ID` | Future | Meta WhatsApp Business Phone Number ID. |

## 3. Important: Persistent Disk for SQLite

> **Warning:** Render's default container filesystem is **ephemeral** — every redeploy or restart wipes local files, including `paychase.db`.

To keep your customers, invoices, and activity logs across deploys:
1. Attach a **Render Persistent Disk** (e.g. mounted at `/var/data`, 1 GB is plenty for an SME).
2. Set `PAYCHASE_DB=/var/data/paychase.db` in Environment Variables.
3. Back up `/var/data/paychase.db` periodically (or migrate to Postgres when scaling beyond one business).

## 4. WhatsApp Cloud API Next Steps (Automated Sending)

Right now PayChase uses **manual `wa.me` click-to-chat** so you can start recovering payments on day 1 with zero Meta approval wait. When ready to automate:

1. **Meta App Setup**: Create a Business app in [Meta for Developers](https://developers.facebook.com/), add the **WhatsApp** product, and link your business phone number.
2. **Template Approval**: Submit utility templates in WhatsApp Manager matching the 4 reminder tones (`friendly`, `polite`, `firm`, `final`) with variables for customer name, invoice number, amount, and due date.
3. **Webhook Setup**: Add `GET /webhooks/whatsapp` (hub challenge verification) and `POST /webhooks/whatsapp` (verify `X-Hub-Signature-256`, extract sender phone + text, and route into `log_inbound_reply()`).
4. **Live Send**: Set `DRY_RUN=false`, `WHATSAPP_TOKEN`, and `WHATSAPP_PHONE_ID` to dispatch approved templates via `https://graph.facebook.com/v20.0/{PHONE_ID}/messages`.
