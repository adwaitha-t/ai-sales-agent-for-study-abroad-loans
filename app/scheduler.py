"""Background scheduler: autonomous follow-ups every minute, nightly QA audit + daily management
report once a day (after DAILY_REPORT_HOUR_IST). No manual trigger needed.

A plain daemon thread keeps the deployment to a single process. In a multi-instance deployment
this moves to a cron/queue worker (docs/02-architecture.md).
"""
import os
import threading
import time
import traceback
from zoneinfo import ZoneInfo

from . import config, db, followups, learning, reports

IST = ZoneInfo(config.TIMEZONE)
_stop = threading.Event()


def tick() -> dict:
    out = {"followups": followups.run_due()}
    now_ist = db.now().astimezone(IST)
    today = now_ist.strftime("%Y-%m-%d")
    if now_ist.hour >= config.DAILY_REPORT_HOUR_IST and db.get_setting("last_report_date") != today:
        db.set_setting("last_report_date", today)  # claim first, so a slow run is not repeated
        try:
            out["audit"] = len(learning.audit_recent(hours=24))
        except Exception as e:
            out["audit_error"] = str(e)
        out["report"] = reports.generate_daily_report(hours=24)["report_id"]
    return out


def _loop():
    while not _stop.is_set():
        try:
            tick()
        except Exception:
            traceback.print_exc()
        _stop.wait(config.SCHEDULER_INTERVAL_S)


def start():
    if os.getenv("SCHEDULER_ENABLED", "1") != "1":
        return
    t = threading.Thread(target=_loop, name="scheduler", daemon=True)
    t.start()


def stop():
    _stop.set()
