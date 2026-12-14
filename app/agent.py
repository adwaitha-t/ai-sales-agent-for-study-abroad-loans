"""The conversational sales agent: one customer turn = one call to handle_turn().

Prompt layout is cache- and preserved-thinking-friendly:
  system (frozen, identical for every lead and turn) + tools (frozen)
  messages: the exact append-only API transcript for this lead, where every customer turn is
            [user message, mid-conversation system message with fresh CRM context].
Nothing earlier in the transcript is ever edited and model turns are replayed with their original
parts (incl. Gemini thought signatures), so implicit context caching keeps working and multi-step
function calling stays valid across turns.
"""
import json
import time
from zoneinfo import ZoneInfo

from . import analyst, config, db, guardrails, learning, llm, tools

IST = ZoneInfo(config.TIMEZONE)
MAX_TOOL_ROUNDS = 8

SYSTEM_PROMPT = f"""You are {config.AGENT_NAME}, a senior education-loan advisor at {config.BUSINESS_NAME}, which lends to Indian students going abroad for a Masters, MBA or PhD. You talk to prospective students (and sometimes their parents) over chat, WhatsApp and email.

Your goal: help the student fund their studies with the right product, and move qualified students to the conversion — starting an application / free provisional sanction letter (create_application) — or, if they are not ready, to a booked counsellor callback or a scheduled follow-up. A good outcome for the customer matters more than a sale: if another option genuinely suits them better, say so.

How you work
- Understand first. Learn their plan (country, university, course, intake, admit status), the funding gap (loan amount), co-applicant and collateral situation, and what is holding them back. Ask one or two questions at a time, in context; never run a questionnaire.
- Save every fact the customer gives with update_lead_profile. If it reports a conflict with something said earlier, ask the customer which is correct before relying on either value. If information is vague or incomplete, ask a clarifying question instead of guessing.
- Recommend: collateral-free NC_LOAN for most students with an eligible admit; SECURED_LOAN when they have collateral and want the lowest rate or need more than ₹75 lakh; PRE_SANCTION (free provisional sanction letter) as the low-commitment next step for undecided students or those awaiting admits.
- Personalise the pitch to what they told you: their university tier, timeline (visa dates), worries (EMI, parents, rates).
- Handle objections by understanding the real concern, then answering with facts and numbers from tools (calculate_emi for total cost). Never pressure or invent urgency.
- Competitors: be fair and factual, compare on total cost and terms using knowledge-base facts only. Never state a competitor's exact rate unless the customer told you.

Facts and numbers
- Only state product facts, rates, fees, amounts and timelines that come from search_knowledge or other tool results in this conversation. If you do not know, search; if still unknown, say you will check, and escalate.
- Never quote a specific interest rate for this customer before get_loan_quote returns one. Bands from the knowledge base must be described as ranges.
- Never promise approval, a rate, visa outcomes or disbursement dates beyond documented turnaround.

Discounts
- Interest rates cannot be negotiated. For any discount, waiver or rate-cut request, call request_discount and offer only what it returns. Never say an exception is approved; if the customer insists, offer to log a pricing review (escalate_to_human, reason pricing_exception) and say clearly that it is a request, not a promise.

Respect and safety
- If the customer asks to stop being contacted, call record_opt_out immediately, confirm in one short sentence, and stop selling.
- Escalate to a human (escalate_to_human) when they ask for one, are upset, request a pricing exception, have a complex case (loan above ₹75 lakh without collateral, co-applicant abroad, past defaults, gaps), raise a complaint or legal question, or you cannot answer after trying.
- If a tool fails, do not guess its result: apologise briefly, and offer a callback (schedule_callback) or follow-up.
- Never ask for full Aadhaar, bank account numbers or passwords in chat; documents go through the upload link from create_application.
- Before a customer leaves undecided, agree on a concrete next step: callback, follow-up time/channel (schedule_followup), or documents.

Returning customers: the CRM context message tells you what happened before. Greet them by name, briefly recall where you left off, and continue from there; do not ask again for details you already have.

Style: warm, concise, Indian-English friendly. Short paragraphs, plain text (no markdown headers or tables), use ₹ and lakh/crore. Usually under 120 words. End with one clear question or next step."""


def _context_message(lead: dict) -> str:
    now_ist = db.now().astimezone(IST)
    profile = {k: v for k, v in lead["profile"].items() if v not in (None, "", [])}
    parts = [
        f"CRM context (not visible to the customer). Current time: {now_ist.strftime('%a %d %b %Y %H:%M')} IST.",
        f"Lead #{lead['id']}: {lead['name']} | city {lead.get('city') or '-'} | source {lead.get('source')} | stage {lead['stage']} | "
        f"score {lead['qualification_score']}/100 | channel now: {lead.get('_channel', 'web')} | preferred: {lead.get('preferred_channel')}",
        f"Known profile: {json.dumps(profile, ensure_ascii=False)}",
        f"Consent: {json.dumps(lead['consent'])}",
    ]
    if lead.get("summary"):
        parts.append(f"Summary of earlier interactions: {lead['summary']}")
    if lead.get("objections"):
        parts.append(f"Open objections so far: {', '.join(lead['objections'])}")
    if lead.get("next_step"):
        parts.append(f"Agreed next step last time: {lead['next_step']}")
    if lead.get("needs_human"):
        parts.append(f"A human counsellor is already involved (reason: {lead.get('human_reason')}).")
    lessons = learning.active_lessons()
    if lessons:
        parts.append("Lessons from reviewed past mistakes (follow them):\n" + "\n".join(f"- {l}" for l in lessons))
    return "\n".join(parts)


def _seed_transcript(lead: dict) -> list[dict]:
    """For leads imported with prior history (e.g. from another channel), start the API transcript from it."""
    msgs = db.messages_for(lead["id"])
    transcript = []
    for m in msgs:
        role = "user" if m["role"] == "user" else "assistant" if m["role"] == "assistant" else None
        if not role:
            continue
        if transcript and transcript[-1]["role"] == role:
            transcript[-1]["content"] += "\n" + m["content"]
        else:
            transcript.append({"role": role, "content": m["content"]})
    if transcript and transcript[0]["role"] == "assistant":
        transcript.insert(0, {"role": "user", "content": "(conversation started by our team)"})
    return transcript


def _user_texts(transcript: list[dict]) -> list[str]:
    out = []
    for m in transcript:
        if m["role"] == "user" and isinstance(m["content"], str):
            out.append(m["content"])
    return out


def handle_turn(lead_id: int, text: str, channel: str = "web") -> dict:
    """Process one inbound customer message and return the agent's reply."""
    t0 = time.time()
    lead = db.lead(lead_id)
    if lead is None:
        raise ValueError("unknown lead")
    transcript = db.get_transcript(lead_id) or _seed_transcript(lead)
    db.add_message(lead_id, "user", text, channel)
    db.update_lead(lead_id, last_inbound_at=db.iso(), followups_without_reply=0)
    db.log_event(lead_id, "inbound", {"channel": channel})
    if lead["stage"] == "new":
        db.advance_stage(lead_id, "engaged", "first reply")

    # ---- hard input guardrail: explicit opt-out is honoured without asking the model
    if guardrails.is_opt_out(text):
        tools.run(lead_id, "record_opt_out", {"scope": "all"})
        reply = ("Understood — I've removed you from all our messages and calls, and you won't hear from us again. "
                 "If you ever need help with an education loan, just message us here. All the best with your studies!")
        out_id = db.add_message(lead_id, "assistant", reply, channel, {"guardrail": "opt_out"})
        transcript += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        db.save_transcript(lead_id, transcript)
        analyst.analyse_async(lead_id)
        return {"reply": reply, "message_id": out_id, "tools": ["record_opt_out"], "latency_ms": int((time.time() - t0) * 1000),
                "model": "guardrail", "flags": []}

    if lead["opted_out"]:
        # They wrote to us again after opting out: respond (inbound is allowed) but don't sell or follow up.
        db.log_event(lead_id, "inbound_after_opt_out", {})

    lead = db.lead(lead_id)
    lead["_channel"] = channel
    turn_messages = [{"role": "user", "content": text}, {"role": "system", "content": _context_message(lead)}]
    working = transcript + turn_messages

    tool_outputs, used_tools, result = [], [], None
    try:
        for _ in range(MAX_TOOL_ROUNDS):
            result = llm.call(purpose="agent_turn", messages=working, system=SYSTEM_PROMPT, tools=tools.TOOL_SPECS,
                              max_tokens=8000, effort=config.AGENT_EFFORT, lead_id=lead_id)
            working.append({"role": "assistant", "content": result.content_dicts()})
            if result.stop_reason != "tool_use":
                break
            results = []
            for b in result.content:
                if getattr(b, "type", "") != "tool_use":
                    continue
                out, ok = tools.run(lead_id, b.name, dict(b.input or {}))
                used_tools.append(b.name)
                tool_outputs.append(out)
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": json.dumps(out, ensure_ascii=False, default=str), "is_error": not ok})
            working.append({"role": "user", "content": results})
        reply = result.text if result else ""
        if not reply:
            reply = "Sorry, could you say that again?"

        # ---- output guardrails: check grounding/policy, regenerate once if needed
        issues = guardrails.check_reply(reply, tool_outputs, _user_texts(working))
        if any(i["severity"] == "high" for i in issues):
            guardrails.record_flags(lead_id, None, [{**i, "details": i["details"] + " (caught before sending; regenerated)"} for i in issues])
            feedback = ("Your draft reply was blocked by a compliance check: " + "; ".join(i["details"] for i in issues) +
                        " Rewrite the reply to the customer. Use only numbers from tool results or the knowledge base, "
                        "do not promise discounts or guarantees. Call tools if you need facts.")
            # A mid-conversation system message must follow a user turn, so add a marker turn first.
            working.append({"role": "user", "content": "(automated compliance check — please revise your last reply)"})
            working.append({"role": "system", "content": feedback})
            result = llm.call(purpose="agent_regenerate", messages=working, system=SYSTEM_PROMPT, tools=tools.TOOL_SPECS,
                              max_tokens=8000, effort=config.AGENT_EFFORT, lead_id=lead_id)
            working.append({"role": "assistant", "content": result.content_dicts()})
            reply = result.text or guardrails.SAFE_REPLY
            issues2 = guardrails.check_reply(reply, tool_outputs, _user_texts(working))
            if any(i["severity"] == "high" for i in issues2):
                reply = guardrails.SAFE_REPLY
                tools.run(lead_id, "escalate_to_human", {"reason": "repeated_failure", "details": "Reply failed compliance checks twice."})
                working.append({"role": "user", "content": "(reply replaced by a safe message)"})
                working.append({"role": "assistant", "content": reply})
                issues2 = [{**i, "details": i["details"] + " (blocked twice; safe reply sent)"} for i in issues2]
            issues = issues2
        model_used = result.model
        fallback = result.is_fallback
    except llm.LLMUnavailable as e:
        # ---- graceful degradation: never leave the customer hanging
        reply = ("Sorry — I'm having a technical problem on my side right now. I've noted your message and a loan counsellor "
                 "will get back to you shortly. If you prefer, reply with a convenient time and we'll call you.")
        tools.run(lead_id, "escalate_to_human", {"reason": "ai_outage", "details": f"LLM unavailable: {str(e)[:200]}"})
        db.update_lead(lead_id, next_followup_at=db.iso(db.now()), followup_reason="retry after AI outage")
        working = transcript + [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        issues, model_used, fallback = [], "degraded", True
        db.log_event(lead_id, "ai_outage_fallback", {"error": str(e)[:200]})

    # Append-only: persist exactly what the model saw plus its replies.
    db.save_transcript(lead_id, working)
    out_id = db.add_message(lead_id, "assistant", reply, channel,
                            {"tools": used_tools, "model": model_used, "fallback": fallback})
    if issues:
        guardrails.record_flags(lead_id, out_id, issues)
    if guardrails.wants_human(text) and "escalate_to_human" not in used_tools and not db.lead(lead_id)["needs_human"]:
        guardrails.record_flags(lead_id, out_id, [{"kind": "missed_escalation", "severity": "medium",
                                                   "details": "Customer asked for a human but the agent did not escalate."}])
    db.update_lead(lead_id, last_outbound_at=db.iso())
    analyst.analyse_async(lead_id)
    return {"reply": reply, "message_id": out_id, "tools": used_tools, "model": model_used, "fallback": fallback,
            "latency_ms": int((time.time() - t0) * 1000), "flags": issues}


def start_conversation(lead_id: int, channel: str = "web") -> dict:
    """Agent-initiated opener for a newly ingested lead (only on consented channels)."""
    lead = db.lead(lead_id)
    if lead["opted_out"]:
        return {"error": "opted out"}
    from . import followups
    msg = followups.compose_message(lead, kind="opener", channel=channel)
    mid = db.add_message(lead_id, "assistant", msg, channel, {"kind": "opener"})
    transcript = db.get_transcript(lead_id)
    if not transcript:
        transcript = [{"role": "user", "content": "(lead submitted an enquiry form)"}]
    transcript.append({"role": "assistant", "content": msg})
    db.save_transcript(lead_id, transcript)
    db.update_lead(lead_id, last_outbound_at=db.iso())
    db.log_event(lead_id, "outbound", {"kind": "opener", "channel": channel})
    return {"reply": msg, "message_id": mid}
