"""Lead qualification and conversion-probability scoring.

Deliberately a transparent scorecard, not an ML model: on day one there are no labelled outcomes
to train on, and sales managers need to see why a lead is "hot". Every feature here becomes a
column for a gradient-boosted model once ~1,000 closed leads exist (docs/03-model-selection.md).
"""
import math

REQUIRED_FOR_QUALIFIED = ["country", "university", "course", "intake", "loan_amount_lakh", "admit_status"]


def missing_fields(profile: dict) -> list[str]:
    return [f for f in REQUIRED_FOR_QUALIFIED if profile.get(f) in (None, "", "unknown")]


def score(profile: dict, signals: dict | None = None) -> dict:
    signals = signals or {}
    pts, why = 0, []
    if profile.get("admit_status") == "admitted":
        pts += 25; why.append("has admit (+25)")
    elif profile.get("admit_status") == "applied":
        pts += 12; why.append("applications submitted (+12)")
    tier = profile.get("university_tier")
    if tier == 1:
        pts += 15; why.append("Tier 1 university (+15)")
    elif tier == 2:
        pts += 10; why.append("Tier 2 university (+10)")
    elif tier == 3:
        pts += 4; why.append("Tier 3 university (+4)")
    amt = profile.get("loan_amount_lakh")
    if isinstance(amt, (int, float)):
        if 15 <= amt <= 75:
            pts += 15; why.append("loan need fits NC_LOAN (+15)")
        elif amt > 75:
            pts += 8; why.append("large need, secured route (+8)")
        else:
            pts += 4; why.append("small loan need (+4)")
    if profile.get("has_coapplicant") is True:
        pts += 10; why.append("co-applicant available (+10)")
    if profile.get("intake_months_away") is not None and profile["intake_months_away"] <= 6:
        pts += 10; why.append("intake within 6 months (+10)")
    if profile.get("eligible") is False:
        pts -= 40; why.append("fails eligibility (-40)")
    pts += min(len([f for f in REQUIRED_FOR_QUALIFIED if profile.get(f)]) * 2, 12)
    if signals.get("sentiment") == "positive":
        pts += 5
    elif signals.get("sentiment") == "negative":
        pts -= 5
    if signals.get("quote_given"):
        pts += 5; why.append("received quote (+5)")
    pts = max(0, min(100, pts))
    # logistic mapping calibrated so ~70 points ≈ 50% chance of starting an application
    prob = 1 / (1 + math.exp(-(pts - 70) / 10))
    label = "hot" if pts >= 70 else "warm" if pts >= 45 else "cold"
    return {"score": pts, "conversion_prob": round(prob, 2), "label": label, "reasons": why,
            "missing": missing_fields(profile)}
