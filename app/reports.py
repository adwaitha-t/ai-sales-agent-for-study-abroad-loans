"""Reporting and business intelligence.

compute_metrics() is pure SQL/Python, so every number in a report is exact and reproducible.
The LLM only writes the narrative layer (patterns, problems, recommended actions) on top of the
computed metrics — it never produces the numbers itself.
"""
import json
import statistics
from collections import Counter
from datetime import timedelta
from zoneinfo import ZoneInfo

from . import channels, config, db, learning, llm

IST = ZoneInfo(config.TIMEZONE)


def _pct(a, b):
    return round(100 * a / b, 1) if b else 0.0


def _p(values, q):
    if not values:
        return 0
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def compute_metrics(hours: int = 24) -> dict:
    now = db.now()
    since = db.iso(now - timedelta(hours=hours))
    leads = [db.lead(r["id"]) for r in db.q("SELECT id FROM leads")]
    total = len(leads)
    stages = Counter(l["stage"] for l in leads)
    engaged = sum(1 for l in leads if l["stage"] not in ("new",))
    reached = {s: sum(1 for l in leads if _reached(l, s)) for s in db.STAGE_ORDER}
    conversions = db.q("SELECT lead_id, data_json, created_at FROM events WHERE type='conversion'")
    conv_period = [c for c in conversions if c["created_at"] >= since]
    callbacks = db.q("SELECT * FROM callbacks")
    quotes = [json.loads(r["data_json"]) for r in db.q("SELECT data_json FROM events WHERE type='quote_given'")]

    objections = Counter(o for l in leads for o in l["objections"])
    lost = Counter(l["lost_reason"] for l in leads if l["stage"] in ("lost", "opted_out") and l["lost_reason"])
    product_interest = Counter(p for l in leads for p in l["products"])
    quote_products = Counter(q["product_id"] for q in quotes)
    amounts = [q["amount_lakh"] for q in quotes]

    fu_sent = db.q("SELECT lead_id, created_at FROM events WHERE type='followup_sent'")
    fu_replied = 0
    for f in fu_sent:
        if db.q1("SELECT 1 FROM messages WHERE lead_id=? AND role='user' AND created_at>?", (f["lead_id"], f["created_at"])):
            fu_replied += 1
    upcoming = db.q("SELECT id,name,next_followup_at,followup_channel,followup_reason,stage,conversion_prob FROM leads "
                    "WHERE next_followup_at IS NOT NULL AND opted_out=0 ORDER BY next_followup_at LIMIT 20")

    calls = db.q("SELECT * FROM llm_calls WHERE created_at>=?", (since,))
    ok_calls = [c for c in calls if c["ok"]]
    turn_lat = [c["latency_ms"] for c in ok_calls if c["purpose"] == "agent_turn"]
    turn_msgs = db.q("SELECT meta_json FROM messages WHERE role='assistant' AND created_at>=?", (since,))
    cost = sum(c["cost_usd"] for c in calls)
    convs = db.q("SELECT COUNT(DISTINCT lead_id) n FROM messages WHERE role='user' AND created_at>=?", (since,))[0]["n"]
    tools_ = db.q("SELECT name, ok FROM tool_calls WHERE created_at>=?", (since,))
    flags = db.q("SELECT kind, severity, status FROM ai_flags WHERE created_at>=?", (since,))
    fallbacks = sum(1 for c in calls if c["is_fallback"] and c["ok"])
    outages = db.q("SELECT COUNT(*) n FROM events WHERE type='ai_outage_fallback' AND created_at>=?", (since,))[0]["n"]
    user_turns = db.q("SELECT COUNT(*) n FROM messages WHERE role='user' AND created_at>=?", (since,))[0]["n"]

    escalations = db.q("SELECT e.id, e.lead_id, l.name, e.reason, e.details, e.status, e.created_at FROM escalations e "
                       "JOIN leads l ON l.id=e.lead_id ORDER BY e.id DESC")
    hot = sorted([l for l in leads if l["stage"] not in ("converted", "application_started", "lost", "opted_out")],
                 key=lambda l: -l["conversion_prob"])[:10]

    return {
        "generated_at_ist": now.astimezone(IST).strftime("%d %b %Y %H:%M IST"),
        "period_hours": hours,
        "funnel": {
            "total_leads": total,
            "new_leads_in_period": sum(1 for l in leads if l["created_at"] >= since),
            "current_stage_counts": dict(stages),
            "reached_stage": reached,
            "engaged_rate_pct": _pct(engaged, total),
            "qualified_rate_pct": _pct(reached["qualified"], total),
            "conversion_rate_pct": _pct(reached["application_started"], total),
            "conversion_rate_of_qualified_pct": _pct(reached["application_started"], reached["qualified"]),
            "conversions_total": len(conversions), "conversions_in_period": len(conv_period),
            "callbacks_booked": len(callbacks),
            "opted_out": stages.get("opted_out", 0), "lost": stages.get("lost", 0),
        },
        "dispositions": dict(Counter(l["disposition"] or "none" for l in leads)),
        "intents": dict(Counter(l["intent"] or "none" for l in leads)),
        "sentiment": dict(Counter(l["sentiment"] or "none" for l in leads)),
        "objections": dict(objections.most_common()),
        "lost_reasons": dict(lost.most_common()),
        "product_demand": {"interest": dict(product_interest), "quotes_by_product": dict(quote_products),
                           "avg_quoted_amount_lakh": round(statistics.mean(amounts), 1) if amounts else 0,
                           "total_quoted_amount_lakh": round(sum(amounts), 1)},
        "followups": {"sent_total": len(fu_sent), "replied_after_followup": fu_replied,
                      "reply_rate_pct": _pct(fu_replied, len(fu_sent)),
                      "upcoming": upcoming},
        "escalations": {"open": [e for e in escalations if e["status"] == "open"][:20],
                        "by_reason": dict(Counter(e["reason"] for e in escalations))},
        "hot_leads_to_act_on": [{"id": l["id"], "name": l["name"], "stage": l["stage"], "prob": l["conversion_prob"],
                                 "disposition": l["disposition"], "next_step": l["next_step"]} for l in hot],
        "ai_ops": {
            "llm_calls": len(calls), "llm_success_rate_pct": _pct(len(ok_calls), len(calls)),
            "fallback_model_calls": fallbacks, "degraded_replies_ai_outage": outages,
            "agent_turn_latency_ms_p50": _p(turn_lat, 0.5), "agent_turn_latency_ms_p95": _p(turn_lat, 0.95),
            "cost_usd_period": round(cost, 4),
            "cost_by_purpose_usd": {k: round(sum(c["cost_usd"] for c in calls if c["purpose"] == k), 4)
                                    for k in sorted({c["purpose"] for c in calls})},
            "conversations_in_period": convs, "customer_turns_in_period": user_turns,
            "cost_per_conversation_usd": round(cost / convs, 4) if convs else 0,
            "cost_per_conversion_usd": round(cost / len(conv_period), 4) if conv_period else None,
            "tokens_in": sum(c["input_tokens"] or 0 for c in calls), "tokens_out": sum(c["output_tokens"] or 0 for c in calls),
            "cache_read_tokens": sum(c["cache_read"] or 0 for c in calls),
            "tool_calls": len(tools_), "tool_error_rate_pct": _pct(sum(1 for t in tools_ if not t["ok"]), len(tools_)),
            "guardrail_flags": dict(Counter(f["kind"] for f in flags)),
            "replies_in_period": len(turn_msgs),
            "qa_scores_30d": learning.qa_scores(),
        },
        "lead_summaries": [{"id": l["id"], "name": l["name"], "stage": l["stage"], "disposition": l["disposition"],
                            "score": l["qualification_score"], "summary": l["summary"], "next_step": l["next_step"]}
                           for l in leads if l["updated_at"] >= since],
    }


def _reached(lead: dict, stage: str) -> bool:
    order = db.STAGE_ORDER
    if lead["stage"] in order:
        return order.index(lead["stage"]) >= order.index(stage)
    hist = db.q("SELECT data_json FROM events WHERE lead_id=? AND type='stage_change'", (lead["id"],))
    seen = {json.loads(h["data_json"])["to"] for h in hist} | {json.loads(h["data_json"])["from"] for h in hist}
    return any(s in seen and order.index(s) >= order.index(stage) for s in order)


def _table(d: dict, k="Item", v="Count") -> str:
    if not d:
        return "_none_\n"
    rows = "\n".join(f"| {a} | {b} |" for a, b in d.items())
    return f"| {k} | {v} |\n|---|---|\n{rows}\n"


def render_numbers(m: dict) -> str:
    f, ai = m["funnel"], m["ai_ops"]
    out = [f"## Key numbers\n",
           f"| Metric | Value |\n|---|---|\n| Total leads | {f['total_leads']} |\n| New leads (period) | {f['new_leads_in_period']} |\n"
           f"| Engaged | {f['engaged_rate_pct']}% |\n| Qualified | {f['qualified_rate_pct']}% |\n"
           f"| Converted (application started) | {f['conversion_rate_pct']}% of all, {f['conversion_rate_of_qualified_pct']}% of qualified |\n"
           f"| Conversions (period / total) | {f['conversions_in_period']} / {f['conversions_total']} |\n"
           f"| Callbacks booked | {f['callbacks_booked']} |\n| Lost / opted out | {f['lost']} / {f['opted_out']} |\n"
           f"| Follow-ups sent / reply rate | {m['followups']['sent_total']} / {m['followups']['reply_rate_pct']}% |\n",
           "## Funnel (leads that reached each stage)\n", _table(f["reached_stage"], "Stage", "Leads"),
           "## Dispositions\n", _table(m["dispositions"], "Disposition", "Leads"),
           "## Customer intent\n", _table(m["intents"], "Intent", "Leads"),
           "## Objections raised\n", _table(m["objections"], "Objection", "Leads"),
           "## Product demand\n", _table(m["product_demand"]["quotes_by_product"], "Product quoted", "Quotes"),
           f"Average quoted amount: ₹{m['product_demand']['avg_quoted_amount_lakh']} lakh; total quoted ₹{m['product_demand']['total_quoted_amount_lakh']} lakh.\n",
           "## Lost sales\n", _table(m["lost_reasons"], "Reason", "Leads"),
           "## AI performance, latency and cost\n",
           f"| Metric | Value |\n|---|---|\n| LLM calls (success) | {ai['llm_calls']} ({ai['llm_success_rate_pct']}%) |\n"
           f"| Fallback-model calls / degraded replies | {ai['fallback_model_calls']} / {ai['degraded_replies_ai_outage']} |\n"
           f"| Agent turn latency p50 / p95 | {ai['agent_turn_latency_ms_p50']} ms / {ai['agent_turn_latency_ms_p95']} ms |\n"
           f"| Cost (period) | ${ai['cost_usd_period']} (≈ ₹{round(ai['cost_usd_period'] * config.USD_INR, 2)}) |\n"
           f"| Cost per conversation | ${ai['cost_per_conversation_usd']} |\n| Cost per conversion | {('$' + str(ai['cost_per_conversion_usd'])) if ai['cost_per_conversion_usd'] is not None else 'n/a'} |\n"
           f"| Tool calls / error rate | {ai['tool_calls']} / {ai['tool_error_rate_pct']}% |\n"
           f"| Guardrail flags | {', '.join(f'{k}: {v}' for k, v in ai['guardrail_flags'].items()) or 'none'} |\n"
           f"| QA audit scores (30d avg, 1-5) | {', '.join(f'{k}: {v}' for k, v in ai['qa_scores_30d'].items()) or 'not run yet'} |\n",
           "## Lead-level summaries (active in period)\n"]
    for l in m["lead_summaries"][:30]:
        out.append(f"- **#{l['id']} {l['name']}** — {l['stage']} / {l['disposition'] or '-'} (score {l['score']}): "
                   f"{(l['summary'] or '-')} _Next:_ {l['next_step'] or '-'}")
    out.append("\n## Follow-up queue\n")
    for u in m["followups"]["upcoming"]:
        when = db.parse(u["next_followup_at"]).astimezone(IST).strftime("%d %b %H:%M")
        out.append(f"- {when} IST · #{u['id']} {u['name']} via {u['followup_channel']} — {u['followup_reason']}")
    out.append("\n## Open escalations\n")
    for e in m["escalations"]["open"]:
        out.append(f"- #{e['lead_id']} {e['name']}: {e['reason']} — {e['details']}")
    return "\n".join(out)


NARRATIVE_PROMPT = """You are the head of sales analytics at an education-loan lender writing the daily management report about the AI sales agent's pipeline. Below are the exact metrics computed by the system (JSON). Write the narrative part of the report in markdown:

## Executive summary  (3-4 bullets: the most important facts and what changed)
## What is working
## Problems and risks  (be specific; cite the numbers; include AI-quality problems such as guardrail flags, fallbacks, latency or cost)
## Patterns in objections and lost sales  (what is driving non-conversion)
## Recommended actions for today  (5-8 concrete, owner-tagged actions, e.g. [Sales], [Product], [Pricing], [AI team]; include specific leads by name/id to call)

Rules: use only numbers present in the JSON; do not invent figures; if data is thin, say so and recommend what to measure. Max 450 words."""


def narrative(m: dict) -> str:
    if config.LLM_MODE == "mock":
        top_obj = next(iter(m["objections"]), "none")
        return ("## Executive summary\n"
                f"- {m['funnel']['total_leads']} leads in pipeline; conversion {m['funnel']['conversion_rate_pct']}%.\n"
                f"- Most common objection: {top_obj}.\n"
                "\n## Recommended actions for today\n- [Sales] Call the hot leads listed below.\n"
                "- [AI team] Review open guardrail flags.\n\n_(Mock mode narrative — set GEMINI_API_KEY for the AI-written analysis.)_")
    slim = {k: v for k, v in m.items() if k not in ("lead_summaries",)}
    slim["lead_summaries"] = [{k: v for k, v in l.items()} for l in m["lead_summaries"][:25]]
    res = llm.call(purpose="daily_report", messages=[{"role": "user", "content": NARRATIVE_PROMPT + "\n\n" +
                                                      json.dumps(slim, ensure_ascii=False, default=str)}],
                   models=[config.REPORT_MODEL, config.FALLBACK_MODEL], max_tokens=6000, effort="medium")
    return res.text


def generate_daily_report(hours: int = 24, deliver: bool = True) -> dict:
    m = compute_metrics(hours)
    try:
        story = narrative(m)
    except llm.LLMUnavailable as e:
        story = f"_AI narrative unavailable ({e}); numbers below are complete._"
    date = db.now().astimezone(IST).strftime("%Y-%m-%d")
    md = (f"# {config.BUSINESS_NAME} — AI Sales Agent daily report\n_{m['generated_at_ist']} · last {hours}h_\n\n"
          f"{story}\n\n{render_numbers(m)}\n")
    rid = db.x("INSERT INTO reports(report_date,markdown,metrics_json,created_at) VALUES(?,?,?,?)",
               (date, md, json.dumps(m, default=str), db.iso()))
    config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (config.REPORTS_DIR / f"daily-report-{date}-{rid}.md").write_text(md, encoding="utf-8")
    deliveries = []
    if deliver:
        link = f"{config.PUBLIC_BASE_URL}/admin#reports"
        for addr in config.MANAGEMENT_EMAILS or ["management@demo.local"]:
            deliveries.append(channels.send(None, "email", addr, md, subject=f"AI sales daily report {date}", kind="report"))
        if config.SLACK_WEBHOOK_URL:
            deliveries.append(channels.send(None, "slack", "slack", story[:3000] + f"\n\nFull report: {link}", kind="report"))
    db.set_setting("last_report_date", date)
    db.log_event(None, "report_generated", {"report_id": rid})
    return {"report_id": rid, "markdown": md, "deliveries": deliveries}
