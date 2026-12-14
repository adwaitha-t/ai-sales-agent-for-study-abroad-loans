# 1. Business understanding

## The business
**Leap Finance–style study-abroad education lending** (demo name: "Leap Finance (demo)"). The lender funds Indian students going abroad for a Masters, MBA or PhD. Its products (illustrative figures, see `data/knowledge/`):

| Product | Who it is for | Key terms (demo values) |
|---|---|---|
| **NC_LOAN** – collateral-free loan | Students with an eligible admit who do not want to pledge property | ₹10–75 lakh, 11.25–13.50% floating, 1% fee after sanction, moratorium = course + 6 months, no prepayment charges |
| **SECURED_LOAN** – via partner banks | Families with property/FDs wanting the lowest rate, or needing > ₹75 lakh | ₹20 lakh–₹1.5 crore, 9.50–11.00%, slower (12–20 days) |
| **PRE_SANCTION** – provisional sanction letter | Undecided students, students awaiting admits, visa proof of funds | Free, no obligation; the usual first commitment |
| Counsellor callback | Anyone who wants a human | Free, 10:00–20:00 IST Mon–Sat |

> The figures are illustrative and must be replaced with the official rate card before any real use. Product data lives only in `data/knowledge/*.md` and `data/universities.json`, and can be edited live from the admin dashboard.

## Target customer segments
1. **Admitted STEM Masters students** (US/Canada/Germany), needing ₹25–60 lakh, salaried parent as co-applicant. This is the largest segment and the best fit for NC_LOAN.
2. **Students waiting on admits** who apply to 5–8 universities. They need proof of funds for the visa and are not ready to commit. PRE_SANCTION fits them.
3. **Collateral-rich families** who are rate-sensitive and compare with public-sector banks. SECURED_LOAN fits them.
4. **MBA students** with larger tickets (₹50 lakh+), who need more hand-holding and get human escalation sooner.
5. **Parents as decision-makers**. They are often the real buyer and join the conversation later.

## The existing sales journey
Lead (website form, webinar, partner counsellor, referral) → first call by a loan counsellor (usually within 24–48 h) → discovery (admit, university, amount, co-applicant) → eligibility + indicative quote → objections, competitor comparison, family discussion → application + documents → provisional sanction → final sanction → disbursement.

**Where it leaks today**
- Speed to lead: intent decays within hours. Students apply to several lenders, and the first credible answer often wins.
- Counsellor capacity is spent on unqualified or not-yet-ready leads (no admit yet, ineligible country or course).
- Follow-ups are inconsistent. "I'll discuss with my parents" leads go cold, and the nudge timing depends on whoever owns the lead.
- Objections are answered unevenly (rate vs. bank, collateral fear, EMI worry), and discounts get promised informally.
- Managers get funnel numbers late and without the *why* (which objections, which lost reasons).

## Customer pain points and common objections
| Objection | What is really behind it | How the agent handles it |
|---|---|---|
| "Your rate is higher than SBI" | Comparing the headline rate only | Compares total cost with `calculate_emi`, plus collateral, speed and fees. Offers SECURED_LOAN honestly if they have property. |
| "I'll decide after all my admits come" | Fear of committing early | Offers the free PRE_SANCTION letter: no obligation, and it helps the visa |
| "My parents need to discuss" | The parent is the decision-maker | Books a callback that includes the parents and sends a summary |
| "What will my EMI be? Can I repay?" | Repayment anxiety | Explains the moratorium and shows real EMI numbers. Never promises salaries. |
| "Give me a discount" | Negotiation habit / a competitor quote | Strict policy: only the authorised EARLY_BIRD/REFERRAL offers. Exceptions are logged as requests, never approved. |
| "Prodigy/MPOWER don't need a co-applicant" | Co-applicant friction | Fair comparison: USD loan and USD EMIs vs a rupee loan with the 80E tax benefit |

## What counts as a conversion
- **Primary conversion:** an application is started and the document checklist and upload link are accepted (`application_started`), which also requests the free provisional sanction. This is the first point where the customer has committed effort, and it predicts disbursement best.
- **Secondary conversion:** a *qualified* lead books a counsellor callback.
- **Funnel stages:** `new → engaged → qualified → recommended (quote given) → application_started → converted (disbursed, owned by credit team)`. Terminal stages are `lost` (with reason) and `opted_out`.

## Where AI creates measurable value
| Lever | Mechanism | Metric to watch |
|---|---|---|
| Speed to lead | Agent answers 24×7 within seconds, and an opener goes out at ingestion | Time to first response, engaged rate |
| Counsellor productivity | Agent qualifies, quotes and handles routine objections; humans get only escalations and hot leads, with summaries | Leads per counsellor, share of human time on hot leads |
| Conversion | Consistent objection handling, the PRE_SANCTION low-commitment step, timely personalised follow-ups | Qualified→application rate, follow-up reply rate |
| Leakage control | Discount policy enforced in code; no hallucinated rates | Unauthorised-discount incidents (target 0), guardrail flags |
| Management insight | Every conversation becomes disposition, objections and lost reason, and a daily report with recommended actions | Time to insight; actions taken |
| Compliance | Consent, quiet hours, opt-out honoured in code | Opt-out SLA (immediate), messages to non-consented channels (target 0) |
