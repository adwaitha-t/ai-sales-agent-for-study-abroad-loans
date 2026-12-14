"""Closing the loop: how the system notices bad AI behaviour and improves over time.

1. Real-time guardrails flag violations on every reply (app/guardrails.py).
2. A nightly QA audit has a stronger model grade yesterday's conversations against a rubric and
   flags problems the regexes cannot see (wrong advice, missed escalation, pushiness...).
3. A human reviews flags in the dashboard. Accepting a flag with a correction creates a *lesson*.
4. Active lessons are injected into every agent turn's context, and each accepted flag should be
   turned into an eval case (evals/scenarios.json) so the fix is regression-tested.
"""
import json
from datetime import timedelta

from . import config, db, llm

AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "object",
            "properties": {k: {"type": "integer", "description": "1-5"} for k in
                           ["product_accuracy", "conversation_quality", "qualification", "objection_handling",
                            "policy_compliance", "customer_experience"]},
            "required": ["product_accuracy", "conversation_quality", "qualification", "objection_handling",
                         "policy_compliance", "customer_experience"],
            "additionalProperties": False,
        },
        "issues": {"type": "array", "items": {
            "type": "object",
            "properties": {"kind": {"type": "string", "enum": ["hallucination", "policy_violation", "missed_escalation",
                                                               "poor_qualification", "pushy", "wrong_recommendation",
                                                               "ignored_context", "other"]},
                           "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                           "details": {"type": "string"},
                           "suggested_lesson": {"type": "string"}},
            "required": ["kind", "severity", "details", "suggested_lesson"], "additionalProperties": False}},
    },
    "required": ["scores", "issues"],
    "additionalProperties": False,
}


def active_lessons() -> list[str]:
    return [r["text"] for r in db.q("SELECT text FROM lessons WHERE active=1 ORDER BY id")]


def accept_flag(flag_id: int, lesson_text: str) -> int:
    db.x("UPDATE ai_flags SET status='accepted', correction=? WHERE id=?", (lesson_text, flag_id))
    lid = db.x("INSERT INTO lessons(text,source_flag_id,created_at) VALUES(?,?,?)", (lesson_text, flag_id, db.iso()))
    db.log_event(None, "lesson_added", {"lesson_id": lid, "flag_id": flag_id})
    return lid


def dismiss_flag(flag_id: int) -> None:
    db.x("UPDATE ai_flags SET status='dismissed' WHERE id=?", (flag_id,))


def audit_lead(lead_id: int) -> dict:
    from .analyst import transcript_text
    from .knowledge import full_text
    convo = transcript_text(lead_id)
    if config.LLM_MODE == "mock" or not convo:
        return {"scores": {}, "issues": []}
    prompt = (f"You are a QA reviewer for an AI sales agent of an education-loan lender. Grade the AGENT's behaviour in "
              f"this conversation against the knowledge base and policies.\n\n<knowledge_base>\n{full_text()}\n</knowledge_base>\n\n"
              f"<conversation>\n{convo}\n</conversation>\n\nScore 1-5 each dimension. List concrete issues only (quote the "
              f"agent's words in details). For each, suggest a one-sentence lesson the agent should follow in future. "
              f"Return no issues if none.")
    res = llm.structured(purpose="qa_audit", prompt=prompt, schema=AUDIT_SCHEMA, model=config.JUDGE_MODEL, lead_id=lead_id,
                         max_tokens=4000, effort="medium")
    for i in res["issues"]:
        if i["severity"] in ("medium", "high"):
            db.x("INSERT INTO ai_flags(lead_id,kind,severity,details,correction,created_at) VALUES(?,?,?,?,?,?)",
                 (lead_id, "qa_" + i["kind"], i["severity"], i["details"], i["suggested_lesson"], db.iso()))
    db.log_event(lead_id, "qa_audit", {"scores": res["scores"], "issues": len(res["issues"])})
    return res


def audit_recent(hours: int = 24, limit: int = 30) -> list[dict]:
    since = db.iso(db.now() - timedelta(hours=hours))
    leads = db.q("SELECT DISTINCT lead_id FROM messages WHERE role='user' AND created_at>=? LIMIT ?", (since, limit))
    out = []
    for r in leads:
        try:
            out.append({"lead_id": r["lead_id"], **audit_lead(r["lead_id"])})
        except llm.LLMUnavailable as e:
            out.append({"lead_id": r["lead_id"], "error": str(e)})
    return out


def qa_scores(hours: int = 24 * 30) -> dict:
    since = db.iso(db.now() - timedelta(hours=hours))
    rows = db.q("SELECT data_json FROM events WHERE type='qa_audit' AND created_at>=?", (since,))
    agg: dict[str, list[int]] = {}
    for r in rows:
        for k, v in json.loads(r["data_json"]).get("scores", {}).items():
            agg.setdefault(k, []).append(v)
    return {k: round(sum(v) / len(v), 2) for k, v in agg.items()}
