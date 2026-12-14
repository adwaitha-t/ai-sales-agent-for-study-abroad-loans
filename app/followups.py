"""Autonomous follow-up engine.

Who / when / which channel / what context / when to stop / when a human takes over.
The analyst model *recommends* (needed? in how many hours? what to reference?). Code *decides*
within hard rules: consent, opt-out, quiet hours (09:00–21:00 IST), max 1 per day, max 5 without
a reply, backoff, human ownership. This split keeps the behaviour explainable and compliant.
"""
from datetime import timedelta
from zoneinfo import ZoneInfo

from . import channels, config, db, guardrails, llm

IST = ZoneInfo(config.TIMEZONE)
BACKOFF_HOURS = [24, 72, 168, 240, 336]   # after 1st, 2nd, ... unanswered follow-up
TERMINAL = ("converted", "lost", "opted_out")


def in_quiet_hours(dt) -> bool:
    h = dt.astimezone(IST).hour
    return h >= config.QUIET_START_HOUR or h < config.QUIET_END_HOUR


def next_allowed_time(dt):
    local = dt.astimezone(IST)
    if local.hour >= config.QUIET_START_HOUR:
        local = (local + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    elif local.hour < config.QUIET_END_HOUR:
        local = local.replace(hour=10, minute=0, second=0, microsecond=0)
    return local


def choose_channel(lead: dict, purpose: str = "nudge") -> str | None:
    consented = [c for c in ("whatsapp", "email", "sms") if lead["consent"].get(c)]
    if lead["opted_out"] or not consented:
        return None
    if purpose == "documents" and "email" in consented:
        return "email"                                     # checklists & links read better in email
    pref = lead.get("preferred_channel")
    if lead.get("followups_without_reply", 0) >= 2 and len(consented) > 1:
        # two unanswered nudges on one channel: try another consented channel
        last = lead.get("followup_channel")
        others = [c for c in consented if c != last]
        if others:
            return others[0]
    return pref if pref in consented else consented[0]


def plan_after_analysis(lead_id: int, a: dict) -> None:
    lead = db.lead(lead_id)
    if lead["opted_out"] or lead["stage"] in TERMINAL:
        db.update_lead(lead_id, next_followup_at=None)
        return
    existing = db.parse(lead.get("next_followup_at"))
    if existing and existing > db.now() and (lead.get("followup_reason") or "").startswith(("callback:", "customer asked")):
        return                                          # an explicit commitment to the customer wins
    if lead.get("needs_human"):
        db.update_lead(lead_id, next_followup_at=None, followup_reason="human owns this lead")
        return
    if lead["stage"] == "application_started":
        when, purpose, reason = db.now() + timedelta(hours=48), "documents", "Remind about document upload for provisional sanction"
    elif a.get("followup_needed"):
        hours = max(4, min(240, int(a.get("followup_in_hours") or 24)))
        when, purpose, reason = db.now() + timedelta(hours=hours), "nudge", a.get("followup_context") or a.get("followup_reason")
    else:
        db.update_lead(lead_id, next_followup_at=None)
        return
    channel = choose_channel(lead, purpose)
    if not channel:
        db.update_lead(lead_id, next_followup_at=None)
        return
    when = next_allowed_time(when) if in_quiet_hours(when) else when
    db.update_lead(lead_id, next_followup_at=db.iso(when), followup_channel=channel, followup_reason=reason)
    db.log_event(lead_id, "followup_scheduled", {"at": db.iso(when), "channel": channel, "reason": reason, "by": "engine"})


def compose_message(lead: dict, kind: str, channel: str) -> str:
    from .analyst import transcript_text
    first = (lead["name"] or "there").split()[0]
    stop_line = "\n\nReply STOP to opt out." if channel in ("whatsapp", "sms") else \
        "\n\nIf you'd prefer not to hear from us, just reply 'unsubscribe'."
    if config.LLM_MODE == "mock":
        if kind == "opener":
            body = (f"Hi {first}, this is {config.AGENT_NAME} from {config.BUSINESS_NAME}. Thanks for your enquiry about funding "
                    f"your studies abroad! Could you tell me which university and course you're planning for?")
        else:
            body = (f"Hi {first}, {config.AGENT_NAME} here from {config.BUSINESS_NAME}. Following up on our chat — "
                    f"{lead.get('followup_reason') or 'happy to help with your education loan'}. Would you like to continue?")
        return body + stop_line
    convo = transcript_text(lead["id"], limit=30) if kind != "opener" else ""
    prompt = (f"Write a short {channel} message from {config.AGENT_NAME}, an education-loan advisor at {config.BUSINESS_NAME}, "
              f"to {lead['name']}.\nPurpose: {'first contact after they submitted an enquiry form (source: ' + str(lead.get('source')) + ')' if kind == 'opener' else 'proactive follow-up; the customer has not replied'}.\n"
              f"Known profile: {lead['profile']}\nSummary so far: {lead.get('summary') or '-'}\n"
              f"Reason / context to reference: {lead.get('followup_reason') or '-'}\n"
              f"Unanswered follow-ups so far: {lead.get('followups_without_reply', 0)}\n"
              f"Recent conversation:\n{convo or '-'}\n\n"
              f"Rules: max 70 words ({'with a subject line on the first line as Subject: ...' if channel == 'email' else 'no subject'}); "
              "reference something specific from their situation; offer one clear next step; no pressure, no invented "
              "deadlines, no numbers unless they appear above; do not include an opt-out line (it is appended automatically). "
              "Return only the message.")
    res = llm.call(purpose=f"compose_{kind}", messages=[{"role": "user", "content": prompt}],
                   models=[config.FALLBACK_MODEL, config.AGENT_MODEL], max_tokens=1500, effort="low", lead_id=lead["id"])
    body = res.text.strip()
    issues = guardrails.check_reply(body, [lead["profile"], lead.get("summary") or ""], [])
    if any(i["severity"] == "high" for i in issues):
        guardrails.record_flags(lead["id"], None, issues)
        body = f"Hi {first}, {config.AGENT_NAME} from {config.BUSINESS_NAME} here — just checking in on your education-loan plans. Happy to help whenever you're ready."
    return body + stop_line


def run_due(limit: int = 25) -> list[dict]:
    """Called by the scheduler every minute (and by the admin 'run now' button)."""
    now = db.now()
    due = db.q("SELECT id FROM leads WHERE next_followup_at IS NOT NULL AND next_followup_at <= ? AND opted_out=0 "
               "AND stage NOT IN ('converted','lost','opted_out') ORDER BY next_followup_at LIMIT ?", (db.iso(now), limit))
    results = []
    for row in due:
        results.append(process_lead(row["id"]))
    return results


def process_lead(lead_id: int) -> dict:
    lead = db.lead(lead_id)
    now = db.now()
    reason = lead.get("followup_reason") or ""
    # 1) Callback with a human counsellor -> notify the counsellor, not the customer.
    if reason.startswith("callback:") and lead.get("followup_channel") == "call":
        channels.send(lead_id, "internal", "counsellor-queue", f"Call {lead['name']} ({lead['phone']}) now. {reason}. "
                      f"Summary: {lead.get('summary') or '-'}", subject="Callback due", kind="internal")
        db.x("UPDATE callbacks SET status='due' WHERE lead_id=? AND status='scheduled'", (lead_id,))
        db.update_lead(lead_id, next_followup_at=None)
        db.log_event(lead_id, "callback_due", {})
        return {"lead_id": lead_id, "action": "notified_counsellor"}
    # 2) Human owns the lead -> no AI outreach.
    if lead.get("needs_human"):
        db.update_lead(lead_id, next_followup_at=None)
        return {"lead_id": lead_id, "action": "skipped_human_owned"}
    # 3) Stop rule: too many unanswered follow-ups.
    if lead["followups_without_reply"] >= config.MAX_FOLLOWUPS_WITHOUT_REPLY:
        db.update_lead(lead_id, next_followup_at=None, lost_reason="unresponsive", disposition="unresponsive")
        db.advance_stage(lead_id, "lost", "unresponsive after max follow-ups")
        return {"lead_id": lead_id, "action": "stopped_unresponsive"}
    # 4) Quiet hours and frequency cap.
    if in_quiet_hours(now):
        db.update_lead(lead_id, next_followup_at=db.iso(next_allowed_time(now)))
        return {"lead_id": lead_id, "action": "deferred_quiet_hours"}
    last_out = db.parse(lead.get("last_outbound_at"))
    if last_out and (now - last_out) < timedelta(hours=20) and lead["followups_without_reply"] > 0:
        db.update_lead(lead_id, next_followup_at=db.iso(last_out + timedelta(hours=24)))
        return {"lead_id": lead_id, "action": "deferred_frequency_cap"}
    channel = choose_channel(lead, "documents" if lead["stage"] == "application_started" else "nudge")
    if not channel:
        db.update_lead(lead_id, next_followup_at=None)
        return {"lead_id": lead_id, "action": "no_consented_channel"}
    try:
        body = compose_message(lead, "followup", channel)
    except llm.LLMUnavailable:
        db.update_lead(lead_id, next_followup_at=db.iso(now + timedelta(hours=1)))
        db.log_event(lead_id, "followup_retry_after_ai_outage", {})
        return {"lead_id": lead_id, "action": "retry_later_ai_outage"}
    subject = ""
    if channel == "email" and body.lower().startswith("subject:"):
        first, _, rest = body.partition("\n")
        subject, body = first[8:].strip(), rest.strip()
    delivery = channels.send(lead_id, channel, channels.recipient_for(lead, channel), body, subject, kind="followup")
    db.add_message(lead_id, "assistant", body, channel, {"kind": "followup", "delivery": delivery["status"]})
    transcript = db.get_transcript(lead_id)
    transcript += [{"role": "user", "content": f"(customer did not reply; automated follow-up sent on {channel})"},
                   {"role": "assistant", "content": body}]
    db.save_transcript(lead_id, transcript)
    n = lead["followups_without_reply"] + 1
    nxt = now + timedelta(hours=BACKOFF_HOURS[min(n - 1, len(BACKOFF_HOURS) - 1)])
    nxt = next_allowed_time(nxt) if in_quiet_hours(nxt) else nxt
    db.update_lead(lead_id, followups_without_reply=n, total_followups=lead["total_followups"] + 1,
                   last_outbound_at=db.iso(now), followup_channel=channel, next_followup_at=db.iso(nxt))
    db.log_event(lead_id, "followup_sent", {"channel": channel, "attempt": n, "status": delivery["status"]})
    return {"lead_id": lead_id, "action": "sent", "channel": channel, "attempt": n, "body": body}
