"""Post-turn conversation analysis: summary, disposition, intent, sentiment, objections,
product interest, recommended follow-up, human-handoff signal.

Runs after every customer turn on a small, cheap model with structured outputs (JSON schema),
off the request path (background thread, debounced per lead). The results feed the CRM fields,
the follow-up engine and every report.
"""
import json
import threading

from . import config, db, llm, scoring

DISPOSITIONS = ["information_gathering", "interested_undecided", "comparing_options", "price_objection",
                "needs_family_discussion", "awaiting_admit", "callback_scheduled", "application_started",
                "not_eligible", "not_interested", "do_not_contact", "needs_human", "unresponsive"]
INTENTS = ["explore_options", "get_quote", "compare_lenders", "apply_now", "negotiate_price", "general_question",
           "opt_out", "complaint", "other"]
OBJECTIONS = ["high_interest_rate", "bank_cheaper", "competitor_offer", "collateral_concern", "repayment_worry",
              "family_approval", "waiting_for_admits", "processing_fee", "trust_concern", "timeline",
              "documentation_burden", "discount_request", "other"]
LOST_REASONS = ["", "took_competitor_loan", "chose_bank_secured_loan", "not_eligible", "plans_dropped_or_deferred",
                "price_too_high", "self_funded_or_scholarship", "unresponsive", "opted_out", "other"]

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "3-5 sentence summary of everything known about this lead and where the conversation stands."},
        "disposition": {"type": "string", "enum": DISPOSITIONS},
        "intent": {"type": "string", "enum": INTENTS},
        "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative"]},
        "objections": {"type": "array", "items": {"type": "string", "enum": OBJECTIONS}},
        "products_interested": {"type": "array", "items": {"type": "string", "enum": ["NC_LOAN", "SECURED_LOAN", "PRE_SANCTION"]}},
        "next_step": {"type": "string", "description": "The concrete agreed or recommended next step."},
        "followup_needed": {"type": "boolean"},
        "followup_in_hours": {"type": "integer", "description": "When to reach out next if the customer goes quiet, 2-240."},
        "followup_reason": {"type": "string"},
        "followup_context": {"type": "string", "description": "What the next message should reference (open question, objection, document)."},
        "needs_human": {"type": "boolean"},
        "human_reason": {"type": "string"},
        "lost_reason": {"type": "string", "enum": LOST_REASONS},
        "info_conflicts": {"type": "array", "items": {"type": "string"}, "description": "Contradictions in what the customer said."},
    },
    "required": ["summary", "disposition", "intent", "sentiment", "objections", "products_interested", "next_step",
                 "followup_needed", "followup_in_hours", "followup_reason", "followup_context", "needs_human",
                 "human_reason", "lost_reason", "info_conflicts"],
    "additionalProperties": False,
}

_timers: dict[int, threading.Timer] = {}
_tlock = threading.Lock()
SYNC = False  # evals/tests set this to True


def analyse_async(lead_id: int, delay: float = 1.5) -> None:
    if SYNC:
        analyse(lead_id)
        return
    with _tlock:
        t = _timers.pop(lead_id, None)
        if t:
            t.cancel()
        t = threading.Timer(delay, _safe_analyse, args=(lead_id,))
        t.daemon = True
        _timers[lead_id] = t
        t.start()


def _safe_analyse(lead_id: int) -> None:
    try:
        analyse(lead_id)
    except Exception as e:  # analysis must never break the conversation
        db.log_event(lead_id, "analysis_failed", {"error": str(e)[:200]})


def transcript_text(lead_id: int, limit: int = 60) -> str:
    rows = db.messages_for(lead_id)[-limit:]
    lines = []
    for m in rows:
        who = "Customer" if m["role"] == "user" else "Agent" if m["role"] == "assistant" else m["role"]
        lines.append(f"[{m['created_at'][:16]} {m['channel']}] {who}: {m['content']}")
    return "\n".join(lines)


def analyse(lead_id: int) -> dict:
    lead = db.lead(lead_id)
    convo = transcript_text(lead_id)
    if not convo:
        return {}
    if config.LLM_MODE == "mock":
        from .mock_llm import heuristic_analysis
        a = heuristic_analysis(lead, convo)
    else:
        prompt = (f"You are a sales-operations analyst for an education-loan lender. Analyse this lead.\n\n"
                  f"CRM profile: {json.dumps(lead['profile'], ensure_ascii=False)}\nStage: {lead['stage']}\n"
                  f"Opted out: {bool(lead['opted_out'])}\nPrevious summary: {lead.get('summary') or '-'}\n\n"
                  f"Conversation (oldest first):\n{convo}\n\n"
                  "Rules: objections = concerns the customer raised, even if resolved. followup_needed is false if the "
                  "customer opted out, converted with nothing pending, or is clearly not interested. needs_human is true for "
                  "explicit requests for a person, anger, pricing exceptions, complex cases, or repeated unanswered questions. "
                  "lost_reason is empty unless the lead is clearly lost.")
        a = llm.structured(purpose="analysis", prompt=prompt, schema=SCHEMA, lead_id=lead_id)
    apply_analysis(lead_id, a)
    return a


def apply_analysis(lead_id: int, a: dict) -> None:
    lead = db.lead(lead_id)
    fields = dict(summary=a["summary"], disposition=a["disposition"], intent=a["intent"], sentiment=a["sentiment"],
                  objections=sorted(set(lead["objections"]) | set(a["objections"])), next_step=a["next_step"])
    prods = sorted(set(lead["products"]) | set(a["products_interested"]))
    fields["products"] = prods
    if lead["stage"] == "application_started":
        fields["disposition"] = "application_started"
    if lead["opted_out"]:
        fields["disposition"] = "do_not_contact"
    if a["needs_human"] and not lead["needs_human"]:
        fields.update(needs_human=1, human_reason=a["human_reason"] or "analyst_flag")
        db.x("INSERT INTO escalations(lead_id,reason,details,created_at) VALUES(?,?,?,?)",
             (lead_id, "analyst_flag", a["human_reason"], db.iso()))
    db.update_lead(lead_id, **fields)
    s = scoring.score(db.lead(lead_id)["profile"], {"sentiment": a["sentiment"],
                      "quote_given": bool(db.q1("SELECT 1 FROM events WHERE lead_id=? AND type='quote_given'", (lead_id,)))})
    db.update_lead(lead_id, qualification_score=s["score"], conversion_prob=s["conversion_prob"])
    if a["lost_reason"] and lead["stage"] not in ("application_started", "converted", "opted_out"):
        db.update_lead(lead_id, lost_reason=a["lost_reason"])
        db.advance_stage(lead_id, "lost", a["lost_reason"])
    from . import followups
    followups.plan_after_analysis(lead_id, a)
    db.log_event(lead_id, "analysed", {"disposition": fields["disposition"], "intent": a["intent"]})
