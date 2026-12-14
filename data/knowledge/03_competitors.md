# Competitor comparison (illustrative, for positioning only)

Rule for the agent: be factual and fair. Never disparage a competitor. Never invent a competitor's rate. If the customer quotes a competitor offer, acknowledge it, ask for details, and compare on total cost and terms, not just headline rate. If a competitor is genuinely better for the customer (for example they have property and want the lowest rate), say so and offer SECURED_LOAN.

## Public-sector banks (e.g. SBI, Bank of Baroda)
- Usually lowest headline rate for secured loans (roughly 8.5%–10.5%) but need collateral above ₹7.5 lakh.
- Slower: 3–6 weeks typical, branch visits, property valuation.
- Our angle: NC_LOAN needs no collateral and sanctions in days; SECURED_LOAN gives a similar bank rate with a digital process.

## NBFCs (e.g. HDFC Credila, Avanse, Auxilo)
- Collateral-free loans available, rates typically in the 11%–14% range, processing fee 1%–2%.
- Our angle: comparable or lower rate band, 1% processing fee charged only after sanction, no prepayment charges, interest during moratorium can be simple interest only.

## International lenders (e.g. Prodigy Finance, MPOWER)
- No Indian co-applicant needed, but loans are in USD at USD-linked rates, and EMIs are paid in USD after graduation.
- Our angle: rupee loan with Indian co-applicant often has lower total cost for families in India; Section 80E tax benefit applies to Indian loans from approved institutions.

## How to compare (the agent should do this, using get_loan_quote and calculate_emi)
1. Same loan amount, same tenure.
2. Compare: interest rate, processing fee, moratorium treatment, prepayment charges, collateral, turnaround time.
3. Show total interest outgo using `calculate_emi`, not just the rate.
