"""Runtime configuration. Everything is overridable with environment variables (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
KNOWLEDGE_DIR = ROOT / "data" / "knowledge"
DB_PATH = Path(os.getenv("DB_PATH", DATA_DIR / "sales_agent.db"))
REPORTS_DIR = Path(os.getenv("REPORTS_DIR", ROOT / "reports"))

BUSINESS_NAME = os.getenv("BUSINESS_NAME", "Leap Finance (demo)")
AGENT_NAME = os.getenv("AGENT_NAME", "Maya")

# "gemini" uses the Google Gemini API; "mock" runs a deterministic offline stand-in so the
# app, UI and pipelines can be exercised without credentials.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
LLM_MODE = os.getenv("LLM_MODE", "gemini" if GEMINI_API_KEY else "mock")

# Model routing (see docs/03-model-selection.md for the reasoning). All overridable by env var.
AGENT_MODEL = os.getenv("AGENT_MODEL", "gemini-3.8-flash")         # customer-facing reasoning + tools
AGENT_EFFORT = os.getenv("AGENT_EFFORT", "low")                    # Gemini thinking_level; low keeps chat fast
FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", "gemini-3.6-flash")   # used when the primary errors / is blocked
ANALYST_MODEL = os.getenv("ANALYST_MODEL", "gemini-3.5-flash-lite")  # summaries, dispositions, intent, sentiment
REPORT_MODEL = os.getenv("REPORT_MODEL", "gemini-4-carbon")        # daily management narrative
JUDGE_MODEL = os.getenv("JUDGE_MODEL", "gemini-4-carbon")          # QA audit + offline eval judge
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "60"))

# USD per 1M tokens: (input, output incl. thinking, cached input). Gemini Developer API standard tier,
# as published Dec 2026. NOTE: 3.8/3.6 Flash prices double from 1 Jan 2027 ($1.50 / $7.50 / $0.15).
PRICES = {
    "gemini-4-carbon": (4.00, 20.00, 0.20),
    "gemini-4-neon": (3.00, 15.00, 0.15),
    "gemini-4-hydrogen": (1.50, 7.50, 0.075),
    "gemini-3.8-flash": (0.75, 3.75, 0.075),
    "gemini-3.6-flash": (0.75, 3.75, 0.075),
    "gemini-3.5-flash-lite": (0.30, 2.50, 0.03),
    "gemini-3.1-flash-lite": (0.25, 1.50, 0.025),
    "gemini-3.1-pro-preview": (2.00, 12.00, 0.20),
    "mock": (0.0, 0.0, 0.0),
    "_default": (1.50, 7.50, 0.15),
}
USD_INR = float(os.getenv("USD_INR", "85"))

# Follow-up policy
TIMEZONE = "Asia/Kolkata"
QUIET_START_HOUR = 21
QUIET_END_HOUR = 9
MAX_FOLLOWUPS_WITHOUT_REPLY = int(os.getenv("MAX_FOLLOWUPS_WITHOUT_REPLY", "5"))
SCHEDULER_INTERVAL_S = int(os.getenv("SCHEDULER_INTERVAL_S", "60"))
DAILY_REPORT_HOUR_IST = int(os.getenv("DAILY_REPORT_HOUR_IST", "9"))

# Delivery. Outbound messages always land in the outbox table. Real email is sent only if SMTP
# is configured AND the recipient is on the allow-list (never contact real customers unasked).
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", SMTP_USER)
EMAIL_ALLOWLIST = {e.strip().lower() for e in os.getenv("EMAIL_ALLOWLIST", "").split(",") if e.strip()}
MANAGEMENT_EMAILS = [e.strip() for e in os.getenv("MANAGEMENT_EMAILS", "").split(",") if e.strip()]
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")  # if set, /admin APIs need ?token= or X-Admin-Token
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000")
