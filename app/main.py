"""HTTP API + static UI. Run: uvicorn app.main:app --reload"""
import json
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, analyst, config, db, followups, knowledge, learning, reports, scheduler, tools

STATIC = config.ROOT / "static"


@asynccontextmanager
async def lifespan(_app):
    db.conn()
    if not db.q1("SELECT id FROM leads LIMIT 1"):
        seed_demo()
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title=f"{config.BUSINESS_NAME} — AI Sales Agent", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def admin_auth(token: str | None = Query(None), x_admin_token: str | None = Header(None)):
    if config.ADMIN_TOKEN and config.ADMIN_TOKEN not in (token, x_admin_token):
        raise HTTPException(401, "admin token required")


# ------------------------------------------------------------------ models

class LeadIn(BaseModel):
    name: str
    phone: str | None = None
    email: str | None = None
    city: str | None = None
    source: str = "website_form"
    consent: dict = {"whatsapp": True, "email": True, "sms": False}
    preferred_channel: str = "whatsapp"
    profile: dict = {}
    start_conversation: bool = True


class ChatIn(BaseModel):
    lead_id: int
    text: str
    channel: str = "web"


class InboundIn(BaseModel):
    sender: str          # phone or email
    text: str


class LessonIn(BaseModel):
    text: str


# ------------------------------------------------------------------ public

@app.get("/", response_class=HTMLResponse)
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/admin", response_class=HTMLResponse)
def admin_page():
    return FileResponse(STATIC / "admin.html")


@app.get("/api/health")
def health():
    return {"ok": True, "llm_mode": config.LLM_MODE, "agent_model": config.AGENT_MODEL,
            "now_ist": db.now().astimezone(followups.IST).strftime("%a %d %b %H:%M IST"),
            "clock_offset_hours": float(db.get_setting("clock_offset_hours", "0") or 0),
            "chaos": {k: db.flag(k) for k in ("chaos_primary_down", "chaos_all_down", "chaos_tools_down")}}


@app.post("/api/leads")
def ingest_lead(body: LeadIn):
    """Lead ingestion (website form / CRM webhook / partner upload)."""
    lead_id = db.create_lead(body.model_dump())
    out = {"lead_id": lead_id}
    if body.start_conversation:
        try:
            out["opener"] = agent.start_conversation(lead_id, "web")
        except Exception as e:  # opener failure must not lose the lead
            out["opener_error"] = str(e)
    return out


@app.get("/api/leads/{lead_id}/messages")
def lead_messages(lead_id: int):
    lead = db.lead(lead_id)
    if not lead:
        raise HTTPException(404)
    return {"lead": {"id": lead["id"], "name": lead["name"], "stage": lead["stage"], "opted_out": lead["opted_out"]},
            "messages": [m for m in db.messages_for(lead_id) if m["role"] in ("user", "assistant")]}


@app.get("/api/leads")
def public_leads():
    return db.q("SELECT id, name, scenario, stage FROM leads ORDER BY id")


@app.post("/api/chat")
def chat(body: ChatIn):
    if not db.lead(body.lead_id):
        raise HTTPException(404, "lead not found")
    return agent.handle_turn(body.lead_id, body.text.strip()[:4000], body.channel)


@app.post("/api/inbound/{channel}")
def inbound(channel: str, body: InboundIn):
    """Simulated WhatsApp/SMS/email webhook: routes an inbound message to the lead by phone/email."""
    field = "email" if channel == "email" else "phone"
    lead = db.q1(f"SELECT id FROM leads WHERE lower({field})=lower(?)", (body.sender,))
    lead_id = lead["id"] if lead else db.create_lead({"name": body.sender, field: body.sender, "source": f"inbound_{channel}",
                                                      "consent": {channel: True}, "preferred_channel": channel})
    return agent.handle_turn(lead_id, body.text, channel)


@app.get("/upload/{token}", response_class=HTMLResponse)
def upload_page(token: str):
    return HTMLResponse("<html><body style='font-family:sans-serif;max-width:560px;margin:40px auto'>"
                        "<h2>Secure document upload (demo)</h2><p>In production this page uploads KYC and income documents "
                        "straight to the loan-origination system. Nothing is uploaded in this demo.</p></body></html>")


# ------------------------------------------------------------------ admin

@app.get("/api/admin/leads", dependencies=[Depends(admin_auth)])
def admin_leads():
    rows = db.q("SELECT id,name,source,scenario,stage,disposition,intent,sentiment,qualification_score,conversion_prob,"
                "needs_human,opted_out,next_followup_at,followup_channel,followups_without_reply,updated_at FROM leads ORDER BY updated_at DESC")
    return rows


@app.get("/api/admin/leads/{lead_id}", dependencies=[Depends(admin_auth)])
def admin_lead(lead_id: int):
    lead = db.lead(lead_id)
    if not lead:
        raise HTTPException(404)
    return {"lead": lead, "messages": db.messages_for(lead_id),
            "tool_calls": db.q("SELECT * FROM tool_calls WHERE lead_id=? ORDER BY id", (lead_id,)),
            "events": db.q("SELECT * FROM events WHERE lead_id=? ORDER BY id", (lead_id,)),
            "flags": db.q("SELECT * FROM ai_flags WHERE lead_id=? ORDER BY id", (lead_id,)),
            "llm_calls": db.q("SELECT * FROM llm_calls WHERE lead_id=? ORDER BY id", (lead_id,)),
            "callbacks": db.q("SELECT * FROM callbacks WHERE lead_id=?", (lead_id,)),
            "applications": db.q("SELECT * FROM applications WHERE lead_id=?", (lead_id,)),
            "outbox": db.q("SELECT * FROM outbox WHERE lead_id=? ORDER BY id", (lead_id,))}


@app.post("/api/admin/leads/{lead_id}/analyse", dependencies=[Depends(admin_auth)])
def admin_analyse(lead_id: int):
    return analyst.analyse(lead_id)


@app.post("/api/admin/leads/{lead_id}/audit", dependencies=[Depends(admin_auth)])
def admin_audit(lead_id: int):
    return learning.audit_lead(lead_id)


@app.post("/api/admin/leads/{lead_id}/opener", dependencies=[Depends(admin_auth)])
def admin_opener(lead_id: int):
    return agent.start_conversation(lead_id)


@app.get("/api/admin/metrics", dependencies=[Depends(admin_auth)])
def admin_metrics(hours: int = 24 * 30):
    return reports.compute_metrics(hours)


@app.post("/api/admin/reports/generate", dependencies=[Depends(admin_auth)])
def admin_generate_report(hours: int = 24):
    return reports.generate_daily_report(hours)


@app.get("/api/admin/reports", dependencies=[Depends(admin_auth)])
def admin_reports():
    return db.q("SELECT id, report_date, created_at FROM reports ORDER BY id DESC LIMIT 30")


@app.get("/api/admin/reports/{rid}", dependencies=[Depends(admin_auth)])
def admin_report(rid: int):
    r = db.q1("SELECT * FROM reports WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    return r


@app.post("/api/admin/followups/run", dependencies=[Depends(admin_auth)])
def admin_run_followups():
    return followups.run_due()


@app.post("/api/admin/clock/advance", dependencies=[Depends(admin_auth)])
def admin_advance_clock(hours: float = 24, run: bool = True):
    """Demo time machine: move the system clock forward and run the follow-up engine."""
    cur = float(db.get_setting("clock_offset_hours", "0") or 0)
    db.set_setting("clock_offset_hours", cur + hours)
    out = {"clock_offset_hours": cur + hours, "now_ist": db.now().astimezone(followups.IST).strftime("%a %d %b %Y %H:%M")}
    if run:
        out["followups"] = followups.run_due()
    return out


@app.post("/api/admin/clock/next", dependencies=[Depends(admin_auth)])
def admin_jump_next_followup():
    """Demo time machine: jump to the next due follow-up (moved into allowed hours) and run the engine."""
    row = db.q1("SELECT MIN(next_followup_at) t FROM leads WHERE next_followup_at IS NOT NULL AND opted_out=0 "
                "AND stage NOT IN ('converted','lost','opted_out')")
    if not row or not row["t"]:
        return {"message": "No follow-ups scheduled."}
    target = db.parse(row["t"])
    if followups.in_quiet_hours(target):
        target = followups.next_allowed_time(target)
    delta_h = max(0.0, (target - db.now()).total_seconds() / 3600 + 0.02)
    return admin_advance_clock(hours=round(delta_h, 3), run=True)


@app.post("/api/admin/clock/reset", dependencies=[Depends(admin_auth)])
def admin_reset_clock():
    db.set_setting("clock_offset_hours", 0)
    return {"clock_offset_hours": 0}


@app.get("/api/admin/chaos", dependencies=[Depends(admin_auth)])
def get_chaos():
    return {k: db.flag(k) for k in ("chaos_primary_down", "chaos_all_down", "chaos_tools_down")}


@app.post("/api/admin/chaos", dependencies=[Depends(admin_auth)])
def set_chaos(key: str, on: bool):
    if key not in ("chaos_primary_down", "chaos_all_down", "chaos_tools_down"):
        raise HTTPException(400)
    db.set_setting(key, "1" if on else "0")
    return get_chaos()


@app.get("/api/admin/flags", dependencies=[Depends(admin_auth)])
def admin_flags(status: str = "open"):
    return db.q("SELECT f.*, l.name FROM ai_flags f LEFT JOIN leads l ON l.id=f.lead_id WHERE f.status=? ORDER BY f.id DESC", (status,))


@app.post("/api/admin/flags/{fid}/accept", dependencies=[Depends(admin_auth)])
def admin_accept_flag(fid: int, body: LessonIn):
    return {"lesson_id": learning.accept_flag(fid, body.text)}


@app.post("/api/admin/flags/{fid}/dismiss", dependencies=[Depends(admin_auth)])
def admin_dismiss_flag(fid: int):
    learning.dismiss_flag(fid)
    return {"ok": True}


@app.get("/api/admin/lessons", dependencies=[Depends(admin_auth)])
def admin_lessons():
    return db.q("SELECT * FROM lessons ORDER BY id DESC")


@app.post("/api/admin/lessons", dependencies=[Depends(admin_auth)])
def admin_add_lesson(body: LessonIn):
    return {"id": db.x("INSERT INTO lessons(text,created_at) VALUES(?,?)", (body.text, db.iso()))}


@app.post("/api/admin/lessons/{lid}/toggle", dependencies=[Depends(admin_auth)])
def admin_toggle_lesson(lid: int):
    db.x("UPDATE lessons SET active=1-active WHERE id=?", (lid,))
    return {"ok": True}


@app.post("/api/admin/audit", dependencies=[Depends(admin_auth)])
def admin_audit_recent(hours: int = 24):
    return learning.audit_recent(hours)


@app.get("/api/admin/outbox", dependencies=[Depends(admin_auth)])
def admin_outbox():
    return db.q("SELECT o.*, l.name FROM outbox o LEFT JOIN leads l ON l.id=o.lead_id ORDER BY o.id DESC LIMIT 200")


@app.get("/api/admin/escalations", dependencies=[Depends(admin_auth)])
def admin_escalations():
    return db.q("SELECT e.*, l.name FROM escalations e JOIN leads l ON l.id=e.lead_id ORDER BY e.id DESC")


@app.post("/api/admin/escalations/{eid}/resolve", dependencies=[Depends(admin_auth)])
def admin_resolve(eid: int, return_to_ai: bool = True):
    e = db.q1("SELECT * FROM escalations WHERE id=?", (eid,))
    if not e:
        raise HTTPException(404)
    db.x("UPDATE escalations SET status='resolved', resolved_at=? WHERE id=?", (db.iso(), eid))
    if return_to_ai and not db.q1("SELECT 1 FROM escalations WHERE lead_id=? AND status='open'", (e["lead_id"],)):
        db.update_lead(e["lead_id"], needs_human=0, human_reason=None)
    return {"ok": True}


@app.get("/api/admin/knowledge", dependencies=[Depends(admin_auth)])
def admin_knowledge():
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(config.KNOWLEDGE_DIR.glob("*.md"))}


class KBIn(BaseModel):
    filename: str
    content: str


@app.post("/api/admin/knowledge", dependencies=[Depends(admin_auth)])
def admin_update_knowledge(body: KBIn):
    """Change product information live (evaluators may do this during the demo)."""
    name = body.filename.replace("/", "").replace("..", "")
    if not name.endswith(".md"):
        raise HTTPException(400, "markdown files only")
    (config.KNOWLEDGE_DIR / name).write_text(body.content, encoding="utf-8")
    knowledge.reload()
    return {"ok": True, "chunks": len(knowledge.chunks())}


@app.post("/api/admin/seed", dependencies=[Depends(admin_auth)])
def admin_seed():
    db.reset_all()
    return seed_demo()


def seed_demo() -> dict:
    data = json.loads((config.ROOT / "data" / "seed_leads.json").read_text(encoding="utf-8"))
    ids = []
    for d in data:
        lead_id = db.create_lead(d)
        ids.append(lead_id)
        tools.normalise_profile(lead_id)
        if d.get("history"):
            past = db.iso(db.now() - timedelta(days=3))
            for m in d["history"]:
                db.x("INSERT INTO messages(lead_id,role,channel,content,meta_json,created_at) VALUES(?,?,?,?,?,?)",
                     (lead_id, m["role"], "whatsapp", m["content"], "{}", past))
            db.update_lead(lead_id, summary=d.get("prior_summary"), stage="engaged", last_inbound_at=past,
                           disposition="needs_family_discussion", objections=["family_approval"],
                           next_step="Customer to discuss with father; offer provisional sanction")
    return {"seeded": ids}
