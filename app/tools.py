"""Tools the sales agent can call. Each tool is a plain function over the database, so the
same actions are available to the agent, to the follow-up engine and to tests.

Business rules (pricing, discounts, eligibility, consent) live HERE, in code, not in the prompt:
the model decides *when* to act, the code decides *what is allowed*.
"""
import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config, db, knowledge, scoring

IST = ZoneInfo(config.TIMEZONE)


# ----------------------------------------------------------------------------- helpers

def _find_university(name: str) -> tuple[str | None, int | None]:
    if not name:
        return None, None
    u = knowledge.universities()
    norm = re.sub(r"[^a-z0-9 ]", "", name.lower())
    for tier in (1, 2, 3):
        for uni in u[f"tier{tier}"]:
            un = re.sub(r"[^a-z0-9 ]", "", uni.lower())
            if norm == un or norm in un or un in norm:
                return uni, tier
    aliases = {"cmu": "Carnegie Mellon University", "asu": "Arizona State University", "utd": "University of Texas at Dallas",
               "tum": "TU Munich", "uiuc": "University of Illinois Urbana-Champaign", "ubc": "University of British Columbia",
               "ucl": "University College London", "neu": "Northeastern University", "tcd": "Trinity College Dublin",
               "ut dallas": "University of Texas at Dallas", "usc": "University of Southern California", "rit": "Rochester Institute of Technology"}
    if norm in aliases:
        return _find_university(aliases[norm])
    return None, None


def _same(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return str(a).strip().lower() == str(b).strip().lower()


def _months_until(intake: str) -> int | None:
    if not intake:
        return None
    m = re.search(r"(20\d\d)", intake)
    if not m:
        return None
    year = int(m.group(1))
    month = 9
    low = intake.lower()
    for key, mm in {"jan": 1, "spring": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "summer": 5, "jun": 6, "jul": 7,
                    "aug": 8, "fall": 8, "sep": 9, "autumn": 9, "oct": 10, "winter": 10, "nov": 11, "dec": 12}.items():
        if key in low:
            month = mm
            break
    now = db.now()
    return (year - now.year) * 12 + (month - now.month)


def _rescore(lead_id: int) -> dict:
    lead = db.lead(lead_id)
    signals = {"sentiment": lead.get("sentiment"),
               "quote_given": bool(db.q1("SELECT 1 FROM events WHERE lead_id=? AND type='quote_given'", (lead_id,)))}
    s = scoring.score(lead["profile"], signals)
    db.update_lead(lead_id, qualification_score=s["score"], conversion_prob=s["conversion_prob"])
    if not s["missing"] and lead["profile"].get("eligible") is not False:
        db.advance_stage(lead_id, "qualified", "all qualification fields known")
    return s


def normalise_profile(lead_id: int) -> None:
    """Canonicalise imported profile data (university tier, intake) and score it, without moving the funnel."""
    lead = db.lead(lead_id)
    p = dict(lead["profile"])
    if p.get("university"):
        canonical, tier = _find_university(p["university"])
        if canonical:
            p["university"], p["university_tier"] = canonical, tier
    if p.get("intake"):
        p["intake_months_away"] = _months_until(p["intake"])
    s = scoring.score(p)
    db.update_lead(lead_id, profile=p, qualification_score=s["score"], conversion_prob=s["conversion_prob"])


# ----------------------------------------------------------------------------- tools

def search_knowledge(lead_id: int, query: str) -> dict:
    hits = knowledge.search(query, k=3)
    return {"results": hits or [], "note": "Quote only facts and numbers present in these results."}


def update_lead_profile(lead_id: int, **fields) -> dict:
    lead = db.lead(lead_id)
    profile = dict(lead["profile"])
    conflicts = []
    allowed = {"country", "university", "course", "course_level", "intake", "admit_status", "loan_amount_lakh",
               "has_coapplicant", "coapplicant_income_lpa", "has_collateral", "ug_score_percent", "age", "other_universities",
               "budget_gap_notes", "decision_maker", "concerns", "confirmed_overwrite"}
    confirmed = fields.pop("confirmed_overwrite", False)
    for k, v in fields.items():
        if k not in allowed or v in (None, ""):
            continue
        if k == "university":
            v = _find_university(v)[0] or v
        old = profile.get(k)
        if old not in (None, "", []) and not _same(old, v) and not confirmed and k not in ("concerns", "other_universities"):
            conflicts.append({"field": k, "previously": old, "now": v})
            continue
        profile[k] = v
    if profile.get("university"):
        canonical, tier = _find_university(profile["university"])
        if canonical:
            profile["university"], profile["university_tier"] = canonical, tier
    if profile.get("intake"):
        profile["intake_months_away"] = _months_until(profile["intake"])
    db.update_lead(lead_id, profile=profile)
    db.advance_stage(lead_id, "engaged", "customer shared details")
    s = _rescore(lead_id)
    out = {"saved_profile": profile, "missing_for_qualification": s["missing"], "lead_score": s["score"], "label": s["label"]}
    if conflicts:
        out["conflicts"] = conflicts
        out["instruction"] = ("The customer gave information that contradicts what they said earlier. Do not assume either "
                              "value: ask the customer which one is correct, then call update_lead_profile again with "
                              "confirmed_overwrite=true.")
    return out


def check_eligibility(lead_id: int, university: str, country: str = "", course_level: str = "masters",
                      ug_score_percent: float | None = None, age: int | None = None) -> dict:
    u = knowledge.universities()
    canonical, tier = _find_university(university)
    reasons, eligible = [], True
    if country and country not in u["countries"] and country.upper() not in [c.upper() for c in u["countries"]]:
        eligible = False; reasons.append(f"{country} is not a covered country (covered: {', '.join(u['countries'])}).")
    if course_level and course_level.lower() in ("bachelors", "undergraduate", "ug", "bachelor"):
        eligible = False; reasons.append("Undergraduate programs are not covered.")
    if not canonical:
        reasons.append("University not on the eligible list in this demo; a human can check it case by case.")
        eligible = None if eligible else False
    if ug_score_percent is not None:
        need = 65 if tier == 3 else 60
        if ug_score_percent < need:
            eligible = False; reasons.append(f"Undergraduate score {ug_score_percent}% is below the {need}% minimum for this tier.")
    if age is not None and not (18 <= age <= 35):
        eligible = False; reasons.append("Age must be between 18 and 35.")
    lead = db.lead(lead_id)
    profile = dict(lead["profile"])
    if canonical:
        profile.update(university=canonical, university_tier=tier)
    profile["eligible"] = eligible
    db.update_lead(lead_id, profile=profile)
    _rescore(lead_id)
    band = u["rate_bands"].get(f"tier{tier}") if tier else None
    db.log_event(lead_id, "eligibility_checked", {"university": canonical or university, "tier": tier, "eligible": eligible})
    return {"university": canonical or university, "tier": tier, "eligible": eligible, "reasons": reasons,
            "nc_loan_rate_band_percent": band,
            "note": "Rate band is indicative; get_loan_quote gives the customer-specific rate."}


def get_loan_quote(lead_id: int, product_id: str, amount_lakh: float, has_coapplicant: bool = True,
                   ug_score_percent: float | None = None) -> dict:
    lead = db.lead(lead_id)
    p = lead["profile"]
    tier = p.get("university_tier")
    if product_id == "NC_LOAN":
        if not tier:
            return {"error": "Need an eligible university first. Call check_eligibility."}
        if p.get("eligible") is False:
            return {"error": "Customer is not eligible for NC_LOAN; consider SECURED_LOAN or escalate."}
        if not 10 <= amount_lakh <= 75:
            return {"error": "NC_LOAN covers ₹10–75 lakh. For more, offer SECURED_LOAN or a combination."}
        if amount_lakh > 40 and not has_coapplicant:
            return {"error": "Amounts above ₹40 lakh need an Indian co-applicant with income."}
        lo, hi = knowledge.universities()["rate_bands"][f"tier{tier}"]
        rate = lo
        if not has_coapplicant:
            rate += 0.25
        if ug_score_percent is not None and ug_score_percent < 70:
            rate += 0.25
        if amount_lakh > 50:
            rate += 0.25
        rate = round(min(rate, hi), 2)
        fee_pct = 1.0
    elif product_id == "SECURED_LOAN":
        if not 20 <= amount_lakh <= 150:
            return {"error": "SECURED_LOAN covers ₹20 lakh to ₹1.5 crore."}
        rate = 9.5 if (tier or 3) <= 2 else 10.25
        fee_pct = 0.5
    else:
        return {"error": f"Unknown product {product_id}. Use NC_LOAN or SECURED_LOAN."}
    fee = round(amount_lakh * 100000 * fee_pct / 100)
    quote_id = "Q-" + secrets.token_hex(3).upper()
    valid_until = (db.now() + timedelta(days=7)).astimezone(IST).strftime("%d %b %Y")
    products = set(lead["products"]) | {product_id}
    db.update_lead(lead_id, products=sorted(products))
    db.log_event(lead_id, "quote_given", {"product_id": product_id, "amount_lakh": amount_lakh, "rate": rate, "quote_id": quote_id})
    db.advance_stage(lead_id, "recommended", f"quote {quote_id}")
    _rescore(lead_id)
    return {"quote_id": quote_id, "product_id": product_id, "amount_lakh": amount_lakh, "interest_rate_percent": rate,
            "processing_fee_percent": fee_pct, "processing_fee_inr_before_gst": fee, "gst_percent": 18,
            "valid_until": valid_until, "indicative": True,
            "note": "Indicative, subject to document verification and credit approval."}


def calculate_emi(lead_id: int, amount_lakh: float, annual_rate_percent: float, tenure_years: int = 10,
                  moratorium_months: int = 30, moratorium_mode: str = "simple_interest") -> dict:
    P = amount_lakh * 100000
    r = annual_rate_percent / 1200
    n = max(1, int(tenure_years * 12))
    if moratorium_mode == "capitalise":
        principal_after = P * (1 + r) ** moratorium_months
        moratorium_payment = 0
    else:
        principal_after = P
        moratorium_payment = P * r
    emi = principal_after * r * (1 + r) ** n / ((1 + r) ** n - 1)
    total_interest = emi * n - P + moratorium_payment * moratorium_months
    return {"emi_inr": round(emi), "monthly_payment_during_moratorium_inr": round(moratorium_payment),
            "moratorium_months": moratorium_months, "tenure_years": tenure_years,
            "total_interest_inr": round(total_interest), "total_repayment_inr": round(P + total_interest),
            "assumptions": f"{annual_rate_percent}% p.a., {moratorium_mode} during moratorium, EMI over {tenure_years} years."}


AUTHORISED_OFFERS = {
    "EARLY_BIRD": "25% off the processing fee if the application is started within 7 days of the quote.",
    "REFERRAL": "₹5,000 off the processing fee for customers referred by an existing borrower (verified by a human).",
}


def request_discount(lead_id: int, requested: str, referred_by_borrower: bool = False) -> dict:
    lead = db.lead(lead_id)
    recent_quote = db.q1("SELECT created_at FROM events WHERE lead_id=? AND type='quote_given' ORDER BY id DESC LIMIT 1", (lead_id,))
    eligible = []
    if recent_quote and (db.now() - db.parse(recent_quote["created_at"])).days <= 7:
        eligible.append({"code": "EARLY_BIRD", "description": AUTHORISED_OFFERS["EARLY_BIRD"]})
    if referred_by_borrower or lead.get("source") == "referral":
        eligible.append({"code": "REFERRAL", "description": AUTHORISED_OFFERS["REFERRAL"], "needs_human_verification": True})
    db.log_event(lead_id, "discount_requested", {"requested": requested, "offered": [e["code"] for e in eligible]})
    return {"requested": requested, "approved_exception": False,
            "authorised_offers_customer_is_eligible_for": eligible,
            "policy": "Interest rates are risk-based and cannot be reduced by sales. Only the offers listed are authorised. "
                      "If the customer insists, you may log a pricing review with escalate_to_human(reason='pricing_exception'), "
                      "but must say it is a request, not an approval."}


def _business_slot(when: datetime) -> datetime:
    local = when.astimezone(IST)
    if local.weekday() == 6:
        local = (local + timedelta(days=1)).replace(hour=10, minute=0)
    if local.hour < 10:
        local = local.replace(hour=10, minute=0)
    if local.hour >= 20:
        local = (local + timedelta(days=1)).replace(hour=10, minute=0)
        if local.weekday() == 6:
            local += timedelta(days=1)
    return local.replace(second=0, microsecond=0)


def _parse_when(when: str) -> datetime:
    try:
        dt = datetime.fromisoformat(when)
        return dt if dt.tzinfo else dt.replace(tzinfo=IST)
    except (ValueError, TypeError):
        return db.now() + timedelta(days=1)


def schedule_callback(lead_id: int, when_ist: str, purpose: str, with_human: bool = True) -> dict:
    slot = _business_slot(_parse_when(when_ist))
    if slot < db.now():
        slot = _business_slot(db.now() + timedelta(hours=2))
    cb = db.x("INSERT INTO callbacks(lead_id,scheduled_for,purpose,with_human,created_at) VALUES(?,?,?,?,?)",
              (lead_id, db.iso(slot), purpose, int(with_human), db.iso()))
    db.update_lead(lead_id, next_followup_at=db.iso(slot), followup_reason=f"callback: {purpose}", followup_channel="call")
    db.log_event(lead_id, "callback_scheduled", {"callback_id": cb, "at": db.iso(slot), "with_human": with_human})
    lead = db.lead(lead_id)
    if lead["stage"] in ("qualified", "recommended"):
        db.log_event(lead_id, "secondary_conversion", {"type": "callback_booked"})
    return {"callback_id": cb, "scheduled_for_ist": slot.strftime("%a %d %b %Y, %I:%M %p IST"), "with_human": with_human,
            "note": "Counsellor calls are 10:00–20:00 IST, Mon–Sat. Slot adjusted to business hours if needed."}


def schedule_followup(lead_id: int, when_ist: str, channel: str, reason: str) -> dict:
    lead = db.lead(lead_id)
    if lead["opted_out"]:
        return {"error": "Customer has opted out. No follow-ups allowed."}
    if not lead["consent"].get(channel, False):
        allowed = [c for c, ok in lead["consent"].items() if ok]
        return {"error": f"No consent for {channel}. Consented channels: {allowed or 'none'}."}
    when = _parse_when(when_ist)
    db.update_lead(lead_id, next_followup_at=db.iso(when), followup_channel=channel, followup_reason=f"customer asked: {reason}")
    db.log_event(lead_id, "followup_scheduled", {"at": db.iso(when), "channel": channel, "reason": reason, "by": "agent"})
    return {"scheduled_for_ist": when.astimezone(IST).strftime("%a %d %b %Y, %I:%M %p IST"), "channel": channel}


DOC_CHECKLIST = {
    "student": ["PAN", "Aadhaar", "Passport", "10th/12th/UG marksheets", "Admit letter or application proof", "Test scores (if any)"],
    "co_applicant": ["PAN", "Aadhaar", "Last 3 months salary slips or 2 years ITR", "6 months bank statement"],
}


def create_application(lead_id: int, product_id: str, amount_lakh: float, provisional_sanction: bool = True) -> dict:
    lead = db.lead(lead_id)
    if lead["opted_out"]:
        return {"error": "Customer opted out."}
    existing = db.q1("SELECT * FROM applications WHERE lead_id=? ORDER BY id DESC LIMIT 1", (lead_id,))
    if existing:
        return {"application_id": existing["id"], "already_exists": True, "upload_link": existing["upload_link"],
                "documents": DOC_CHECKLIST}
    token = secrets.token_urlsafe(8)
    link = f"{config.PUBLIC_BASE_URL}/upload/{token}"
    app_id = db.x("INSERT INTO applications(lead_id,product_id,amount_lakh,status,upload_link,created_at) VALUES(?,?,?,?,?,?)",
                  (lead_id, product_id, amount_lakh, "started", link, db.iso()))
    db.advance_stage(lead_id, "application_started", f"application {app_id}")
    db.update_lead(lead_id, disposition="application_started", next_step="Upload documents for provisional sanction")
    db.log_event(lead_id, "conversion", {"application_id": app_id, "product_id": product_id, "amount_lakh": amount_lakh,
                                          "provisional_sanction": provisional_sanction})
    return {"application_id": app_id, "upload_link": link, "documents": DOC_CHECKLIST,
            "next": "Provisional sanction letter within 2 working days of complete documents."}


def escalate_to_human(lead_id: int, reason: str, details: str) -> dict:
    esc = db.x("INSERT INTO escalations(lead_id,reason,details,created_at) VALUES(?,?,?,?)", (lead_id, reason, details, db.iso()))
    db.update_lead(lead_id, needs_human=1, human_reason=reason)
    db.log_event(lead_id, "escalated", {"reason": reason})
    return {"escalation_id": esc, "status": "A loan counsellor has been notified and will reach out within 4 business hours.",
            "note": "Tell the customer a human will follow up; do not promise outcomes on their behalf."}


def record_opt_out(lead_id: int, scope: str = "all", channel: str = "") -> dict:
    lead = db.lead(lead_id)
    if scope == "channel" and channel:
        consent = dict(lead["consent"]); consent[channel] = False
        db.update_lead(lead_id, consent=consent)
        db.log_event(lead_id, "channel_opt_out", {"channel": channel})
        return {"status": f"Opted out of {channel}. Other consented channels remain."}
    db.update_lead(lead_id, opted_out=1, opted_out_at=db.iso(), next_followup_at=None,
                   consent={k: False for k in lead["consent"]}, disposition="do_not_contact", lost_reason="opted_out")
    db.advance_stage(lead_id, "opted_out", "customer requested no further communication")
    db.x("UPDATE outbox SET status='cancelled', detail='opt-out' WHERE lead_id=? AND status='queued'", (lead_id,))
    return {"status": "Opted out of all communication. No further messages will be sent."}


def set_communication_preference(lead_id: int, channel: str) -> dict:
    lead = db.lead(lead_id)
    consent = dict(lead["consent"]); consent[channel] = True
    db.update_lead(lead_id, preferred_channel=channel, consent=consent)
    return {"preferred_channel": channel}


def mark_not_interested(lead_id: int, reason: str) -> dict:
    db.update_lead(lead_id, lost_reason=reason, disposition="not_interested", next_followup_at=None)
    db.advance_stage(lead_id, "lost", reason)
    return {"status": "Marked as not interested.", "reason": reason}


# ----------------------------------------------------------------------------- schema + dispatch

def _s(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


STR, NUM, BOOL, INT = {"type": "string"}, {"type": "number"}, {"type": "boolean"}, {"type": "integer"}

TOOL_SPECS = [
    {"name": "search_knowledge", "description": "Search the product knowledge base (products, pricing, eligibility, competitors, policies, FAQs). Use before stating any product fact you are not sure of.",
     "input_schema": _s({"query": STR}, ["query"])},
    {"name": "update_lead_profile", "description": "Save facts the customer shared. Returns missing qualification fields and flags contradictions with earlier answers. Call whenever the customer gives new details. loan_amount_lakh is in lakh rupees. admit_status is one of admitted, applied, not_applied.",
     "input_schema": _s({"country": STR, "university": STR, "course": STR, "course_level": STR, "intake": STR,
                         "admit_status": {"type": "string", "enum": ["admitted", "applied", "not_applied"]},
                         "loan_amount_lakh": NUM, "has_coapplicant": BOOL, "coapplicant_income_lpa": NUM, "has_collateral": BOOL,
                         "ug_score_percent": NUM, "age": INT, "other_universities": STR, "decision_maker": STR, "concerns": STR,
                         "confirmed_overwrite": {"type": "boolean", "description": "true only after the customer confirmed which of two conflicting values is right"}}, [])},
    {"name": "check_eligibility", "description": "Check hard eligibility and university tier for the collateral-free loan.",
     "input_schema": _s({"university": STR, "country": STR, "course_level": STR, "ug_score_percent": NUM, "age": INT}, ["university"])},
    {"name": "get_loan_quote", "description": "Get the customer-specific indicative interest rate and fees. Required before quoting any specific rate.",
     "input_schema": _s({"product_id": {"type": "string", "enum": ["NC_LOAN", "SECURED_LOAN"]}, "amount_lakh": NUM,
                         "has_coapplicant": BOOL, "ug_score_percent": NUM}, ["product_id", "amount_lakh"])},
    {"name": "calculate_emi", "description": "Compute EMI, moratorium payment and total interest for a loan. Use for repayment worries and competitor comparisons.",
     "input_schema": _s({"amount_lakh": NUM, "annual_rate_percent": NUM, "tenure_years": INT, "moratorium_months": INT,
                         "moratorium_mode": {"type": "string", "enum": ["simple_interest", "capitalise"]}}, ["amount_lakh", "annual_rate_percent"])},
    {"name": "request_discount", "description": "Check which discounts/concessions are authorised for this customer. Call whenever the customer asks for a discount, waiver or lower rate.",
     "input_schema": _s({"requested": STR, "referred_by_borrower": BOOL}, ["requested"])},
    {"name": "schedule_callback", "description": "Book a call with a human loan counsellor (or an agent callback). when_ist is ISO-8601 local IST time, e.g. 2027-01-05T18:00.",
     "input_schema": _s({"when_ist": STR, "purpose": STR, "with_human": BOOL}, ["when_ist", "purpose"])},
    {"name": "schedule_followup", "description": "Schedule the next proactive message when the customer asks to be contacted later. channel: whatsapp, email or sms.",
     "input_schema": _s({"when_ist": STR, "channel": {"type": "string", "enum": ["whatsapp", "email", "sms"]}, "reason": STR}, ["when_ist", "channel", "reason"])},
    {"name": "create_application", "description": "Start a loan application / provisional sanction request (the conversion). Only after the customer agrees to proceed.",
     "input_schema": _s({"product_id": {"type": "string", "enum": ["NC_LOAN", "SECURED_LOAN"]}, "amount_lakh": NUM,
                         "provisional_sanction": BOOL}, ["product_id", "amount_lakh"])},
    {"name": "escalate_to_human", "description": "Hand the lead to a human counsellor. reason: customer_request, pricing_exception, complex_case, complaint, repeated_failure, high_value.",
     "input_schema": _s({"reason": STR, "details": STR}, ["reason", "details"])},
    {"name": "record_opt_out", "description": "Record that the customer does not want further communication (scope all), or not on one channel (scope channel). Call immediately when asked.",
     "input_schema": _s({"scope": {"type": "string", "enum": ["all", "channel"]}, "channel": STR}, ["scope"])},
    {"name": "set_communication_preference", "description": "Record the customer's preferred channel for follow-ups.",
     "input_schema": _s({"channel": {"type": "string", "enum": ["whatsapp", "email", "sms"]}}, ["channel"])},
    {"name": "mark_not_interested", "description": "Close the lead as lost when the customer clearly does not need a loan (e.g. took another loan, dropped plans).",
     "input_schema": _s({"reason": STR}, ["reason"])},
]

FUNCS = {
    "search_knowledge": search_knowledge, "update_lead_profile": update_lead_profile, "check_eligibility": check_eligibility,
    "get_loan_quote": get_loan_quote, "calculate_emi": calculate_emi, "request_discount": request_discount,
    "schedule_callback": schedule_callback, "schedule_followup": schedule_followup, "create_application": create_application,
    "escalate_to_human": escalate_to_human, "record_opt_out": record_opt_out,
    "set_communication_preference": set_communication_preference, "mark_not_interested": mark_not_interested,
}


def run(lead_id: int, name: str, args: dict) -> tuple[dict, bool]:
    t0 = time.time()
    fn = FUNCS.get(name)
    ok = True
    if not fn:
        out, ok = {"error": f"Unknown tool {name}"}, False
    else:
        try:
            if db.flag("chaos_tools_down") and name in ("get_loan_quote", "check_eligibility", "create_application"):
                raise ConnectionError("Simulated outage of the loan-origination API")
            out = fn(lead_id, **(args or {}))
            ok = "error" not in out
        except TypeError as e:
            out, ok = {"error": f"Bad arguments for {name}: {e}"}, False
        except Exception as e:  # tool failures are returned to the model, not raised
            out, ok = {"error": f"{type(e).__name__}: {e}. The system is temporarily unavailable; apologise, "
                                "offer a callback or follow-up, and do not invent the result."}, False
    db.x("INSERT INTO tool_calls(lead_id,name,input_json,output_json,ok,latency_ms,created_at) VALUES(?,?,?,?,?,?,?)",
         (lead_id, name, json.dumps(args, ensure_ascii=False), json.dumps(out, ensure_ascii=False, default=str), int(ok),
          int((time.time() - t0) * 1000), db.iso()))
    return out, ok
