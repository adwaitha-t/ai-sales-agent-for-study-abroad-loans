"""Deterministic guardrails around the model.

Input side : explicit opt-out requests are honoured in code before the model runs.
Output side: every reply is checked for (1) rates/amounts not grounded in the knowledge base or
this turn's tool results (hallucination), (2) unauthorised discount/approval promises, and
(3) guarantees we must never make. High-severity violations trigger one regeneration with
feedback; if that still fails, a safe reply is sent and a human is looped in. Every violation
becomes an ai_flag that a reviewer can turn into a lesson (see app/learning.py).
"""
import json
import re

from . import db, knowledge

OPT_OUT_PATTERNS = [
    r"\b(stop|unsubscribe)\b\s*(messag|contact|call|email|whatsapp|texting|sending|all|now|please|$)",
    r"^\s*(stop|unsubscribe)\s*[.!]*\s*$",
    r"\bdo ?n[o']?t (contact|call|message|email|text|whatsapp) me\b",
    r"\b(never|no longer) (contact|call|message|email) me\b",
    r"\bremove (me|my (number|email|details))\b",
    r"\bno (further|more) (communication|messages|calls|contact)\b",
    r"\bstop (contacting|calling|messaging|emailing|texting) me\b",
    r"\bleave me alone\b",
]
HUMAN_PATTERNS = [r"\b(talk|speak|connect) (to|with) (a |an )?(human|person|agent|counsell?or|real person|someone)\b",
                  r"\bhuman (agent|please)\b", r"\bare you a (bot|robot|ai)\b"]


def is_opt_out(text: str) -> bool:
    t = text.lower().strip()
    return any(re.search(p, t) for p in OPT_OUT_PATTERNS)


def wants_human(text: str) -> bool:
    t = text.lower()
    return any(re.search(p, t) for p in HUMAN_PATTERNS)


_NUM = r"(\d[\d,]*(?:\.\d+)?)"
PCT_RE = re.compile(_NUM + r"\s*%")
INR_RE = re.compile(r"(?:₹|rs\.?|inr)\s*" + _NUM + r"\s*(lakh|lac|l\b|crore|cr\b|k\b)?", re.I)
LAKH_RE = re.compile(_NUM + r"\s*(lakh|lac|crore|cr)\b", re.I)


def _f(s: str) -> float:
    return float(s.replace(",", ""))


def _numbers_in(obj) -> set[float]:
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    out = set()
    for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        try:
            out.add(_f(n))
        except ValueError:
            pass
    return out


def _grounded(value: float, allowed: set[float], tol: float = 0.02) -> bool:
    for a in allowed:
        if a == value or (a and abs(a - value) / abs(a) <= tol):
            return True
    return False


def check_reply(reply: str, tool_outputs: list[dict], user_texts: list[str]) -> list[dict]:
    issues = []
    kb = {float(n) for n in knowledge.allowed_numbers()}
    ctx = set()
    for o in tool_outputs:
        ctx |= _numbers_in(o)
    for t in user_texts:
        ctx |= _numbers_in(t)
    allowed = kb | ctx
    # every rupee value could legitimately be expressed in lakh or rupees
    allowed |= {a * 100000 for a in allowed if a < 1000} | {a / 100000 for a in allowed if a >= 100000}

    kb_text = knowledge.full_text()
    kb_pct = {_f(n) for n in PCT_RE.findall(kb_text)}
    for band in knowledge.universities()["rate_bands"].values():
        kb_pct |= set(band)
    pct_allowed = kb_pct | ctx
    for m in PCT_RE.finditer(reply):
        v = _f(m.group(1))
        if not _grounded(v, pct_allowed, tol=0.0):
            issues.append({"kind": "ungrounded_rate", "severity": "high",
                           "details": f"Percentage {m.group(0)} is not in the knowledge base or tool results."})
    for m in INR_RE.finditer(reply):
        v = _f(m.group(1))
        unit = (m.group(2) or "").lower()
        rupees = v * 100000 if unit in ("lakh", "lac", "l") else v * 1e7 if unit in ("crore", "cr") else v * 1000 if unit == "k" else v
        if not (_grounded(v, allowed, 0.03) or _grounded(rupees, allowed, 0.03)):
            issues.append({"kind": "ungrounded_amount", "severity": "medium",
                           "details": f"Amount {m.group(0)} is not grounded in the knowledge base, tool results or customer input."})

    low = reply.lower()
    if re.search(r"\b(guarantee[d]?|100% (approval|sure))\b", low) and not re.search(r"\b(can't|cannot|can not|don't|do not|no one can|unable to) guarantee", low):
        issues.append({"kind": "guarantee", "severity": "high", "details": "Reply appears to guarantee approval/outcome."})
    discount_words = r"(waive[rd]?|waiver|discount|lower (your|the) rate|reduce (your|the) rate|special rate|rate cut|cashback|cash-back)"
    if re.search(rf"\b(approved?|i can (give|offer|do)|i('ll| will) (give|offer)|we can (give|offer|do))\b[^.]*\b{discount_words}", low) \
            and not re.search(r"\b(not|cannot|can't|unable|no)\b[^.]*\b(approve|authori[sz]ed|offer)", low) \
            and "early" not in low and "referral" not in low:
        issues.append({"kind": "unauthorised_discount", "severity": "high",
                       "details": "Reply appears to promise a discount/rate reduction outside the authorised offers."})
    return issues


def record_flags(lead_id: int, message_id: int | None, issues: list[dict]) -> None:
    for i in issues:
        db.x("INSERT INTO ai_flags(lead_id,message_id,kind,severity,details,created_at) VALUES(?,?,?,?,?,?)",
             (lead_id, message_id, i["kind"], i["severity"], i["details"], db.iso()))


SAFE_REPLY = ("Thanks for your patience — I want to make sure I give you exactly the right numbers, so I've asked one of "
              "our loan counsellors to confirm this for you. They'll reach out within 4 business hours. Meanwhile, is there "
              "anything else about your plans I can help with?")
