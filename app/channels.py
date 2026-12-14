"""Outbound delivery. Every message is written to the outbox (the audit trail and the demo's
"phone"). Real delivery happens only where it is safe:
- email: only if SMTP is configured AND the recipient is on EMAIL_ALLOWLIST (your own inbox);
- slack: management reports to SLACK_WEBHOOK_URL if configured;
- whatsapp/sms: simulated (a production build plugs in the WhatsApp Business API / an SMS gateway here).
This enforces the assignment rule: no unsolicited communication with real people.
"""
import json
import smtplib
import urllib.request
from email.mime.text import MIMEText

from . import config, db


def send(lead_id: int | None, channel: str, recipient: str, body: str, subject: str = "", kind: str = "followup") -> dict:
    lead = db.lead(lead_id) if lead_id else None
    if lead and kind != "internal":
        if lead["opted_out"]:
            return _record(lead_id, kind, channel, recipient, subject, body, "blocked", "customer opted out")
        if not lead["consent"].get(channel, False):
            return _record(lead_id, kind, channel, recipient, subject, body, "blocked", f"no consent for {channel}")
    status, detail = "simulated", "delivered to demo outbox"
    if channel == "email" and config.SMTP_HOST and recipient and recipient.lower() in config.EMAIL_ALLOWLIST:
        try:
            msg = MIMEText(body, "plain", "utf-8")
            msg["Subject"] = subject or f"{config.BUSINESS_NAME}"
            msg["From"] = config.SMTP_FROM
            msg["To"] = recipient
            with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20) as s:
                s.starttls()
                if config.SMTP_USER:
                    s.login(config.SMTP_USER, config.SMTP_PASSWORD)
                s.send_message(msg)
            status, detail = "sent", "smtp"
        except Exception as e:
            status, detail = "failed", f"smtp error: {e}"
    if channel == "slack" and config.SLACK_WEBHOOK_URL:
        try:
            req = urllib.request.Request(config.SLACK_WEBHOOK_URL, data=json.dumps({"text": body[:39000]}).encode(),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=15).read()
            status, detail = "sent", "slack webhook"
        except Exception as e:
            status, detail = "failed", f"slack error: {e}"
    return _record(lead_id, kind, channel, recipient, subject, body, status, detail)


def _record(lead_id, kind, channel, recipient, subject, body, status, detail) -> dict:
    oid = db.x("INSERT INTO outbox(lead_id,kind,channel,recipient,subject,body,status,detail,created_at,sent_at) "
               "VALUES(?,?,?,?,?,?,?,?,?,?)",
               (lead_id, kind, channel, recipient, subject, body, status, detail, db.iso(),
                db.iso() if status in ("sent", "simulated") else None))
    return {"outbox_id": oid, "status": status, "detail": detail}


def recipient_for(lead: dict, channel: str) -> str:
    return lead.get("email") if channel == "email" else lead.get("phone")
