"""SQLite persistence. One file, WAL mode, a process-wide lock for writes.

SQLite is enough for a single-instance deployment of this size; docs/02-architecture.md explains
the move to Postgres for multi-instance production.
"""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, phone TEXT, email TEXT, source TEXT, city TEXT, scenario TEXT,
  stage TEXT DEFAULT 'new',            -- new, engaged, qualified, recommended, application_started, converted, lost, opted_out
  consent_json TEXT DEFAULT '{}', preferred_channel TEXT DEFAULT 'whatsapp',
  opted_out INTEGER DEFAULT 0, opted_out_at TEXT,
  profile_json TEXT DEFAULT '{}',
  qualification_score INTEGER DEFAULT 0, conversion_prob REAL DEFAULT 0,
  disposition TEXT, intent TEXT, sentiment TEXT, objections_json TEXT DEFAULT '[]', products_json TEXT DEFAULT '[]',
  summary TEXT, next_step TEXT, lost_reason TEXT,
  needs_human INTEGER DEFAULT 0, human_reason TEXT,
  next_followup_at TEXT, followup_channel TEXT, followup_reason TEXT,
  followups_without_reply INTEGER DEFAULT 0, total_followups INTEGER DEFAULT 0,
  last_inbound_at TEXT, last_outbound_at TEXT,
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, role TEXT, channel TEXT DEFAULT 'web',
  content TEXT, meta_json TEXT DEFAULT '{}', created_at TEXT
);
CREATE TABLE IF NOT EXISTS transcripts (      -- exact API message list per lead (kept append-only)
  lead_id INTEGER PRIMARY KEY, messages_json TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS tool_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, name TEXT, input_json TEXT, output_json TEXT,
  ok INTEGER, latency_ms INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS llm_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, purpose TEXT, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER,
  latency_ms INTEGER, cost_usd REAL, ok INTEGER, error TEXT, is_fallback INTEGER DEFAULT 0, created_at TEXT
);
CREATE TABLE IF NOT EXISTS callbacks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, scheduled_for TEXT, purpose TEXT,
  with_human INTEGER DEFAULT 1, status TEXT DEFAULT 'scheduled', created_at TEXT
);
CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, product_id TEXT, amount_lakh REAL,
  status TEXT DEFAULT 'started', upload_link TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS escalations (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, reason TEXT, details TEXT,
  status TEXT DEFAULT 'open', created_at TEXT, resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, kind TEXT, channel TEXT, recipient TEXT,
  subject TEXT, body TEXT, status TEXT DEFAULT 'queued', detail TEXT, created_at TEXT, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS ai_flags (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, message_id INTEGER, kind TEXT, severity TEXT,
  details TEXT, status TEXT DEFAULT 'open', correction TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS lessons (
  id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, source_flag_id INTEGER, active INTEGER DEFAULT 1, created_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, type TEXT, data_json TEXT DEFAULT '{}', created_at TEXT
);
CREATE TABLE IF NOT EXISTS reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT, report_date TEXT, markdown TEXT, metrics_json TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS ix_messages_lead ON messages(lead_id);
CREATE INDEX IF NOT EXISTS ix_llm_created ON llm_calls(created_at);
CREATE INDEX IF NOT EXISTS ix_events_lead ON events(lead_id);
"""


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
    return _conn


def q(sql: str, args: tuple = ()) -> list[dict]:
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql: str, args: tuple = ()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql: str, args: tuple = ()) -> int:
    with _lock:
        cur = conn().execute(sql, args)
        return cur.lastrowid


# ---------- clock (supports a demo "fast-forward" offset) ----------

def now() -> datetime:
    offset = float(get_setting("clock_offset_hours", "0") or 0)
    return datetime.now(timezone.utc) + timedelta(hours=offset)


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).astimezone(timezone.utc).isoformat(timespec="seconds")


def parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    dt = datetime.fromisoformat(ts)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------- settings ----------

def get_setting(key: str, default: str | None = None) -> str | None:
    with _lock:
        row = conn().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: Any) -> None:
    x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
      (key, str(value)))


def flag(key: str) -> bool:
    return (get_setting(key, "0") or "0") in ("1", "true", "True")


# ---------- leads ----------

JSON_FIELDS = ("consent_json", "profile_json", "objections_json", "products_json")


def lead(lead_id: int) -> dict | None:
    row = q1("SELECT * FROM leads WHERE id=?", (lead_id,))
    if row:
        for f in JSON_FIELDS:
            row[f.replace("_json", "")] = json.loads(row.get(f) or ("[]" if f in ("objections_json", "products_json") else "{}"))
    return row


def update_lead(lead_id: int, **fields) -> None:
    if not fields:
        return
    for k in list(fields):
        if k in ("consent", "profile", "objections", "products"):
            fields[k + "_json"] = json.dumps(fields.pop(k), ensure_ascii=False)
    fields["updated_at"] = iso()
    cols = ", ".join(f"{k}=?" for k in fields)
    x(f"UPDATE leads SET {cols} WHERE id=?", (*fields.values(), lead_id))


STAGE_ORDER = ["new", "engaged", "qualified", "recommended", "application_started", "converted"]


def advance_stage(lead_id: int, stage: str, reason: str = "") -> None:
    """Move forward in the funnel only (terminal stages lost/opted_out always apply)."""
    current = lead(lead_id)["stage"]
    if current in ("opted_out",):
        return
    if stage in ("lost", "opted_out") or (
        stage in STAGE_ORDER and current in STAGE_ORDER and STAGE_ORDER.index(stage) > STAGE_ORDER.index(current)
    ) or (current == "lost" and stage in STAGE_ORDER):
        update_lead(lead_id, stage=stage)
        log_event(lead_id, "stage_change", {"from": current, "to": stage, "reason": reason})


def log_event(lead_id: int | None, type_: str, data: dict | None = None) -> None:
    x("INSERT INTO events(lead_id,type,data_json,created_at) VALUES(?,?,?,?)",
      (lead_id, type_, json.dumps(data or {}, ensure_ascii=False), iso()))


def add_message(lead_id: int, role: str, content: str, channel: str = "web", meta: dict | None = None) -> int:
    return x("INSERT INTO messages(lead_id,role,channel,content,meta_json,created_at) VALUES(?,?,?,?,?,?)",
             (lead_id, role, channel, content, json.dumps(meta or {}, ensure_ascii=False), iso()))


def messages_for(lead_id: int) -> list[dict]:
    rows = q("SELECT * FROM messages WHERE lead_id=? ORDER BY id", (lead_id,))
    for r in rows:
        r["meta"] = json.loads(r.pop("meta_json") or "{}")
    return rows


def get_transcript(lead_id: int) -> list[dict]:
    row = q1("SELECT messages_json FROM transcripts WHERE lead_id=?", (lead_id,))
    return json.loads(row["messages_json"]) if row else []


def save_transcript(lead_id: int, messages: list[dict]) -> None:
    x("INSERT INTO transcripts(lead_id,messages_json,updated_at) VALUES(?,?,?) "
      "ON CONFLICT(lead_id) DO UPDATE SET messages_json=excluded.messages_json, updated_at=excluded.updated_at",
      (lead_id, json.dumps(messages, ensure_ascii=False), iso()))


def create_lead(data: dict) -> int:
    ts = iso()
    lead_id = x(
        "INSERT INTO leads(name,phone,email,source,city,scenario,consent_json,preferred_channel,profile_json,created_at,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (data.get("name"), data.get("phone"), data.get("email"), data.get("source", "website_form"), data.get("city"),
         data.get("scenario"), json.dumps(data.get("consent", {"whatsapp": True, "email": True, "sms": False})),
         data.get("preferred_channel", "whatsapp"), json.dumps(data.get("profile", {}), ensure_ascii=False), ts, ts),
    )
    log_event(lead_id, "lead_ingested", {"source": data.get("source")})
    return lead_id


def reset_all() -> None:
    with _lock:
        c = conn()
        for t in ("leads", "messages", "transcripts", "tool_calls", "llm_calls", "callbacks", "applications",
                  "escalations", "outbox", "ai_flags", "events", "reports"):
            c.execute(f"DELETE FROM {t}")
        c.execute("DELETE FROM settings WHERE key NOT LIKE 'chaos_%'")
