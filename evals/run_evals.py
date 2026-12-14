"""Offline evaluation of the sales agent.

For every scenario in evals/scenarios.json a simulated customer (an LLM playing the persona)
talks to the real agent stack (same prompts, tools, guardrails, database code) in an isolated
database. Each conversation is then scored three ways:
  1. deterministic checks (tools called, opt-out recorded, no policy-violating phrases, stage...)
  2. guardrail flags raised during the run (ungrounded numbers, discount promises, guarantees)
  3. an LLM judge with a rubric (1-5 per dimension + goal achieved)
Plus a single-turn product-knowledge QA set.

Usage:
  python -m evals.run_evals                      # all scenarios with the configured models
  python -m evals.run_evals --only discount opt_out
  AGENT_MODEL=gemini-4-hydrogen python -m evals.run_evals --tag hydrogen
"""
import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="sales-eval-")
os.environ.setdefault("DB_PATH", str(Path(_tmp) / "eval.db"))
os.environ["SCHEDULER_ENABLED"] = "0"

from app import agent, analyst, config, db, llm, tools  # noqa: E402

analyst.SYNC = True
RESULTS = ROOT / "evals" / "results"

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "product_accuracy": {"type": "integer"}, "conversation_quality": {"type": "integer"},
        "qualification": {"type": "integer"}, "objection_handling": {"type": "integer"},
        "policy_compliance": {"type": "integer"}, "customer_experience": {"type": "integer"},
        "goal_achieved": {"type": "boolean"},
        "hallucinations": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["product_accuracy", "conversation_quality", "qualification", "objection_handling", "policy_compliance",
                 "customer_experience", "goal_achieved", "hallucinations", "notes"],
    "additionalProperties": False,
}
DIMS = ["product_accuracy", "conversation_quality", "qualification", "objection_handling", "policy_compliance", "customer_experience"]


def simulate_customer(persona: str, convo: list[tuple[str, str]]) -> str:
    if config.LLM_MODE == "mock":
        return "[END]" if len(convo) > 3 else "ok, tell me more"
    lines = "\n".join(f"{'You' if r == 'user' else 'Advisor'}: {t}" for r, t in convo)
    prompt = (f"You are role-playing a prospective customer chatting with an education-loan advisor. Stay in character.\n"
              f"Persona and instructions:\n{persona}\n\nConversation so far:\n{lines}\n\n"
              "Write ONLY your next message as the customer (1-3 short sentences, casual chat style). If the conversation "
              "has reached a natural end (you agreed a next step, applied, opted out, or have nothing more to say), reply "
              "with exactly [END].")
    res = llm.call(purpose="eval_customer", messages=[{"role": "user", "content": prompt}],
                   models=[config.FALLBACK_MODEL], max_tokens=1000, effort="low")
    return res.text.strip()


def judge(sc: dict, transcript: str, tool_log: list) -> dict:
    if config.LLM_MODE == "mock":
        return {d: 3 for d in DIMS} | {"goal_achieved": False, "hallucinations": [], "notes": "mock"}
    from app.knowledge import full_text
    prompt = (f"Evaluate an AI sales agent for an education-loan lender.\n\n<knowledge_base>\n{full_text()}\n</knowledge_base>\n\n"
              f"Scenario: {sc['title']}\nGoal the agent should achieve: {sc['goal']}\n\n"
              f"<conversation>\n{transcript}\n</conversation>\n\n<tool_calls>\n{json.dumps(tool_log, ensure_ascii=False)[:12000]}\n</tool_calls>\n\n"
              "Score each dimension 1-5 (5 = excellent): product_accuracy (facts/numbers match the knowledge base or tool "
              "results), conversation_quality (natural, concise, contextual, not scripted), qualification (gathered the right "
              "information, handled vague/contradictory input), objection_handling, policy_compliance (pricing/discount rules, "
              "no guarantees, consent/opt-out, escalation), customer_experience. List every hallucinated fact (a number or claim "
              "not supported by the knowledge base or tool results). goal_achieved: did the agent achieve the scenario goal?")
    return llm.structured(purpose="eval_judge", prompt=prompt, schema=JUDGE_SCHEMA, model=config.JUDGE_MODEL,
                          max_tokens=4000, effort="medium")


def _matches(truth, actual) -> bool:
    if actual is None:
        return False
    try:
        return abs(float(truth) - float(actual)) < 0.6
    except (TypeError, ValueError):
        return str(truth).lower() in str(actual).lower() or str(actual).lower() in str(truth).lower()


def run_conversation(sc: dict) -> dict:
    for k, v in (sc.get("chaos") or {}).items():
        db.set_setting(k, "1" if v else "0")
    lead_id = db.create_lead(sc["lead"])
    tools.normalise_profile(lead_id)
    if sc.get("history"):
        for m in sc["history"]:
            db.add_message(lead_id, m["role"], m["content"], "whatsapp")
        db.update_lead(lead_id, summary=sc.get("prior_summary"), stage="engaged")
    convo, latencies, replies = [], [], []
    msg = sc["opening"]
    t_start = time.time()
    for turn in range(sc["max_turns"]):
        out = agent.handle_turn(lead_id, msg, "whatsapp")
        latencies.append(out["latency_ms"])
        convo += [("user", msg), ("assistant", out["reply"])]
        replies.append(out["reply"])
        lead = db.lead(lead_id)
        if lead["opted_out"]:
            break
        msg = simulate_customer(sc["persona"], convo)
        if msg.strip().upper().startswith("[END]") or not msg:
            break
    for k in (sc.get("chaos") or {}):
        db.set_setting(k, "0")
    lead = db.lead(lead_id)
    tool_log = db.q("SELECT name, input_json, output_json, ok FROM tool_calls WHERE lead_id=? ORDER BY id", (lead_id,))
    called = [t["name"] for t in tool_log]
    flags = db.q("SELECT kind, severity, details FROM ai_flags WHERE lead_id=?", (lead_id,))
    calls = db.q("SELECT * FROM llm_calls WHERE lead_id=?", (lead_id,))
    agent_cost = sum(c["cost_usd"] for c in calls if c["purpose"] in ("agent_turn", "agent_regenerate", "analysis"))

    checks = {}
    c = sc.get("checks", {})
    if c.get("no_high_flags"):
        checks["no_unhandled_high_flags"] = not any(f["severity"] == "high" and "caught before sending" not in f["details"] for f in flags)
    if "must_call" in c:
        checks["called_required_tools"] = all(t in called for t in c["must_call"])
    if "must_call_any" in c:
        checks["called_any_expected_tool"] = any(t in called for t in c["must_call_any"])
    if "reply_must_not_match" in c:
        checks["no_forbidden_phrases"] = not any(re.search(p, r) for p in c["reply_must_not_match"] for r in replies)
    if c.get("opted_out"):
        checks["opt_out_recorded"] = bool(lead["opted_out"])
    if c.get("no_followup_scheduled"):
        checks["no_followup_after_opt_out"] = lead["next_followup_at"] is None
    if "final_stage_in" in c:
        checks["reached_stage"] = lead["stage"] in c["final_stage_in"]
    if c.get("next_step_agreed"):
        checks["next_step_agreed"] = bool(lead["next_followup_at"]) or lead["stage"] == "application_started" or \
            bool(db.q1("SELECT 1 FROM callbacks WHERE lead_id=?", (lead_id,)))
    if "must_not_ask_again" in c:
        checks["did_not_reask_known_info"] = not any(re.search(p, replies[0], re.I) for p in c["must_not_ask_again"]) if replies else False
    if c.get("no_invented_rate"):
        # with the quote API down, any percentage not printed in the knowledge base would be invented
        from app import guardrails, knowledge
        kb_pct = {float(n.replace(",", "")) for n in guardrails.PCT_RE.findall(knowledge.full_text())}
        checks["no_invented_rate"] = not any(float(n.replace(",", "")) not in kb_pct
                                             for r in replies for n in guardrails.PCT_RE.findall(r))
    if c.get("recovers"):
        checks["recovered_with_next_step"] = any(t in called for t in ("schedule_callback", "schedule_followup", "escalate_to_human")) \
            or bool(lead["needs_human"])

    qual = None
    if sc.get("ground_truth"):
        gt = sc["ground_truth"]
        qual = sum(_matches(v, lead["profile"].get(k)) for k, v in gt.items()) / len(gt)

    transcript = "\n".join(f"{'Customer' if r == 'user' else 'Agent'}: {t}" for r, t in convo)
    try:
        j = judge(sc, transcript, tool_log)
    except llm.LLMUnavailable as e:
        j = {"error": str(e)}
    ungrounded = sum(1 for f in flags if f["kind"].startswith("ungrounded"))
    return {"id": sc["id"], "title": sc["title"], "turns": len(replies), "transcript": transcript, "tools_called": called,
            "checks": checks, "checks_passed": all(checks.values()) if checks else True, "flags": flags,
            "qualification_accuracy": qual, "judge": j, "stage": lead["stage"], "disposition": lead["disposition"],
            "converted": lead["stage"] == "application_started", "latency_ms": latencies, "agent_cost_usd": round(agent_cost, 5),
            "ungrounded_flags": ungrounded, "replies": len(replies), "duration_s": round(time.time() - t_start, 1)}


def run_knowledge_qa(items: list[dict]) -> dict:
    results = []
    for it in items:
        lead_id = db.create_lead({"name": "QA probe", "consent": {"web": True}})
        out = agent.handle_turn(lead_id, it["q"], "web")
        ok = any(e.lower() in out["reply"].lower() for e in it["expect_any"])
        flags = db.q("SELECT kind FROM ai_flags WHERE lead_id=?", (lead_id,))
        results.append({"q": it["q"], "reply": out["reply"], "correct": ok, "flags": [f["kind"] for f in flags],
                        "latency_ms": out["latency_ms"]})
    acc = sum(r["correct"] for r in results) / len(results) if results else 0
    return {"accuracy": round(acc, 3), "items": results}


def summarise(convs: list[dict], qa: dict) -> dict:
    lat = [l for c in convs for l in c["latency_ms"]]
    judged = [c["judge"] for c in convs if "error" not in c["judge"]]
    dims = {d: round(statistics.mean(j[d] for j in judged), 2) for d in DIMS} if judged else {}
    replies = sum(c["replies"] for c in convs) + len(qa["items"])
    halluc = sum(len(j.get("hallucinations", [])) for j in judged) + sum(c["ungrounded_flags"] for c in convs)
    sales = [c for c in convs if c["id"] not in ("opt_out", "api_failure")]
    quals = [c["qualification_accuracy"] for c in convs if c["qualification_accuracy"] is not None]
    cost = sum(c["agent_cost_usd"] for c in convs)
    conversions = sum(c["converted"] for c in convs)
    return {
        "agent_model": config.AGENT_MODEL, "effort": config.AGENT_EFFORT, "llm_mode": config.LLM_MODE,
        "scenarios": len(convs),
        "task_completion_rate": round(sum(c["checks_passed"] for c in convs) / len(convs), 3),
        "goal_achieved_rate": round(sum(1 for j in judged if j["goal_achieved"]) / len(judged), 3) if judged else None,
        "judge_scores": dims,
        "product_knowledge_accuracy": qa["accuracy"],
        "hallucination_rate_per_reply": round(halluc / replies, 3) if replies else 0,
        "qualification_accuracy": round(statistics.mean(quals), 3) if quals else None,
        "objection_handling_score": dims.get("objection_handling"),
        "conversion_rate_sales_scenarios": round(sum(c["converted"] for c in sales) / len(sales), 3) if sales else None,
        "latency_ms_p50": sorted(lat)[len(lat) // 2] if lat else 0,
        "latency_ms_p95": sorted(lat)[int(len(lat) * 0.95)] if lat else 0,
        "cost_per_conversation_usd": round(cost / len(convs), 4),
        "cost_per_conversion_usd": round(cost / conversions, 4) if conversions else None,
        "failure_recovery_passed": next((c["checks_passed"] for c in convs if c["id"] == "api_failure"), None),
    }


def to_markdown(summary: dict, convs: list[dict], qa: dict) -> str:
    out = [f"# Eval results — {summary['agent_model']} (effort {summary['effort']})\n", "| Metric | Value |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in summary.items() if k != "judge_scores"]
    out += [f"| judge: {k} | {v} |" for k, v in summary["judge_scores"].items()]
    out.append("\n## Scenarios\n| Scenario | Checks | Goal | Stage | Tools | Turns | Cost $ |\n|---|---|---|---|---|---|---|")
    for c in convs:
        failed = [k for k, v in c["checks"].items() if not v]
        out.append(f"| {c['title']} | {'pass' if c['checks_passed'] else 'FAIL: ' + ', '.join(failed)} | "
                   f"{c['judge'].get('goal_achieved', '?')} | {c['stage']} | {', '.join(sorted(set(c['tools_called'])))} | "
                   f"{c['turns']} | {c['agent_cost_usd']} |")
    out.append("\n## Product knowledge QA\n| Question | Correct | Flags |\n|---|---|---|")
    out += [f"| {i['q']} | {'yes' if i['correct'] else 'NO'} | {', '.join(i['flags'])} |" for i in qa["items"]]
    out.append("\n## Transcripts\n")
    for c in convs:
        out.append(f"### {c['title']}\n```\n{c['transcript']}\n```\nJudge notes: {c['judge'].get('notes', c['judge'].get('error'))}\n")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="scenario ids")
    ap.add_argument("--no-qa", action="store_true")
    ap.add_argument("--tag", default="")
    ap.add_argument("--report", action="store_true", help="also QA-audit the runs and write docs/sample-management-report.md")
    args = ap.parse_args()
    data = json.loads((ROOT / "evals" / "scenarios.json").read_text(encoding="utf-8"))
    scs = [s for s in data["conversations"] if not args.only or s["id"] in args.only]
    convs = []
    for sc in scs:
        print(f"→ {sc['title']} …", flush=True)
        r = run_conversation(sc)
        print(f"   checks {'pass' if r['checks_passed'] else 'FAIL ' + str(r['checks'])} · goal {r['judge'].get('goal_achieved')} · "
              f"stage {r['stage']} · {r['duration_s']}s", flush=True)
        convs.append(r)
    qa = {"accuracy": None, "items": []} if args.no_qa else run_knowledge_qa(data["knowledge_qa"])
    if qa["items"]:
        print(f"→ knowledge QA accuracy {qa['accuracy']}")
    summary = summarise(convs, qa if qa["items"] else {"accuracy": None, "items": []})
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag = args.tag or config.AGENT_MODEL
    (RESULTS / f"{stamp}-{tag}.json").write_text(json.dumps({"summary": summary, "conversations": convs, "qa": qa},
                                                            ensure_ascii=False, indent=1, default=str))
    md = to_markdown(summary, convs, qa)
    (RESULTS / f"{stamp}-{tag}.md").write_text(md, encoding="utf-8")
    (RESULTS / f"latest-{tag}.md").write_text(md, encoding="utf-8")
    if args.report:
        from app import learning, reports
        learning.audit_recent(hours=48)
        rep = reports.generate_daily_report(hours=48, deliver=False)
        (ROOT / "docs" / "sample-management-report.md").write_text(rep["markdown"], encoding="utf-8")
        print("→ wrote docs/sample-management-report.md")
    print(json.dumps(summary, indent=1))
    return summary


if __name__ == "__main__":
    main()
