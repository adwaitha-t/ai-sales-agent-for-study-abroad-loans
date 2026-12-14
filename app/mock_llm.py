"""Offline stand-in for the Gemini API (LLM_MODE=mock).

It is NOT the product: it exists so the app, the database flows, the UI, the follow-up engine and
the reports can be run and tested without credentials or cost. It picks tools with keyword rules
and writes template replies from tool results.
"""
import itertools
import json
import re

from .llm import block

_ids = itertools.count(1)


def _last_user_text(messages):
    for m in reversed(messages):
        if m["role"] == "user" and isinstance(m["content"], str) and not m["content"].startswith("("):
            return m["content"]
    return ""


def _schema_default(s):
    t = s.get("type")
    if "enum" in s:
        return s["enum"][0]
    if t == "object":
        return {k: _schema_default(v) for k, v in s.get("properties", {}).items()}
    if t == "array":
        return []
    if t == "boolean":
        return False
    if t in ("integer", "number"):
        return 24
    return ""


def _tool(name, **inp):
    return block(type="tool_use", id=f"toolu_mock_{next(_ids)}", name=name, input=inp)


def respond(purpose, messages, tools=None, output_schema=None):
    if output_schema:
        return {"content": [block(type="text", text=json.dumps(_schema_default(output_schema)))], "stop_reason": "end_turn"}
    if not tools:
        return {"content": [block(type="text", text="(mock) Thanks — noted.")], "stop_reason": "end_turn"}
    last = messages[-1]
    if last["role"] == "user" and isinstance(last["content"], list) and last["content"] and last["content"][0].get("type") == "tool_result":
        outs = [json.loads(r["content"]) for r in last["content"]]
        return {"content": [block(type="text", text=_reply_from(outs))], "stop_reason": "end_turn"}
    text = _last_user_text(messages).lower()
    calls = []
    if re.search(r"discount|waive|lower (the )?rate|cheaper for me|special price", text):
        calls.append(_tool("request_discount", requested=text[:80]))
    elif re.search(r"human|person|counsell?or|call me", text):
        calls.append(_tool("escalate_to_human", reason="customer_request", details=text[:120]))
    elif re.search(r"\b(apply|proceed|let'?s do it|go ahead|start the application)\b", text):
        calls.append(_tool("create_application", product_id="NC_LOAN", amount_lakh=30))
    elif re.search(r"sbi|bank|credila|avanse|prodigy|mpower|competitor", text):
        calls.append(_tool("search_knowledge", query="competitor comparison bank NBFC"))
    else:
        m = re.search(r"(\d+)\s*(lakh|lac|l\b)", text)
        uni = re.search(r"(northeastern|waterloo|manchester|tu munich|monash|arizona state|trinity|stanford|carnegie|toronto|rwth)", text)
        profile = {}
        if m:
            profile["loan_amount_lakh"] = float(m.group(1))
        if uni:
            profile["university"] = uni.group(1).title()
        if profile:
            calls.append(_tool("update_lead_profile", **profile))
        if uni:
            calls.append(_tool("check_eligibility", university=uni.group(1).title()))
        if not calls:
            calls.append(_tool("search_knowledge", query=text[:100] or "products"))
    return {"content": calls, "stop_reason": "tool_use"}


def _reply_from(outs):
    o = outs[-1]
    if "authorised_offers_customer_is_eligible_for" in o:
        offers = o["authorised_offers_customer_is_eligible_for"]
        extra = (" What I can offer is: " + offers[0]["description"]) if offers else ""
        return "I understand wanting the best deal. Our interest rates are risk-based, so I can't reduce them." + extra + " Shall we continue?"
    if "escalation_id" in o:
        return "Sure — I've asked a loan counsellor to reach out to you within 4 business hours."
    if "upload_link" in o:
        return f"Done! Your application is started. Please upload your documents here: {o['upload_link']}"
    if "tier" in o:
        return f"{o['university']} is a Tier {o['tier']} university on our list. How much funding do you need?"
    if "results" in o and o["results"]:
        return "Here's what I found: " + o["results"][0]["text"][:300]
    if "missing_for_qualification" in o:
        miss = o["missing_for_qualification"]
        return "Thanks, noted. " + (f"Could you also share your {miss[0].replace('_', ' ')}?" if miss else "Shall I get you a quote?")
    if "error" in o:
        return "Sorry, I couldn't fetch that right now. Can I arrange a callback?"
    return "Thanks! Tell me a bit more about your plans."


def heuristic_analysis(lead, convo):
    t = convo.lower()
    objections = [k for k, pat in {"high_interest_rate": r"rate.*(high|too)", "bank_cheaper": r"sbi|bank",
                                   "competitor_offer": r"credila|avanse|prodigy|mpower", "discount_request": r"discount|waive",
                                   "family_approval": r"(dad|mom|parents|father|mother)", "repayment_worry": r"emi|repay"}.items()
                  if re.search(pat, t)]
    disp = ("do_not_contact" if lead["opted_out"] else "application_started" if lead["stage"] == "application_started"
            else "price_objection" if "discount_request" in objections or "high_interest_rate" in objections
            else "comparing_options" if "competitor_offer" in objections or "bank_cheaper" in objections
            else "needs_family_discussion" if "family_approval" in objections else "interested_undecided")
    return {"summary": f"{lead['name']} — {lead['profile'].get('university', 'university unknown')}, stage {lead['stage']}. (mock analysis)",
            "disposition": disp, "intent": "explore_options", "sentiment": "neutral", "objections": objections,
            "products_interested": ["NC_LOAN"], "next_step": "Follow up on open questions",
            "followup_needed": not lead["opted_out"], "followup_in_hours": 24, "followup_reason": "continue conversation",
            "followup_context": "their open questions", "needs_human": False, "human_reason": "", "lost_reason": "",
            "info_conflicts": []}
