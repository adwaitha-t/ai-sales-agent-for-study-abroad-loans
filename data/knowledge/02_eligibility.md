# Eligibility and qualification

## Hard eligibility (all must be true for NC_LOAN)
1. Indian citizen, age 18–35.
2. Admitted (or applications submitted) to a Masters, MBA, PhD or eligible PG diploma.
3. University is on the eligible list (about 900 universities across USA, Canada, UK, Germany, Ireland, Australia). University tier is returned by the `check_eligibility` tool.
4. Undergraduate score of at least 60% (or 6.5 CGPA on 10) for Tier 1/2 universities; 65% for Tier 3.
5. Intake within the next 12 months.

## University tiers (examples — the tool has the full list)
- Tier 1: MIT, Stanford, Carnegie Mellon, Georgia Tech, University of Toronto, Imperial College London, TU Munich, University of Melbourne, Northeastern University, Arizona State University.
- Tier 2: University of Texas at Dallas, Stevens Institute of Technology, University of Waterloo, University of Leeds, Trinity College Dublin, Monash University, RWTH Aachen.
- Tier 3: smaller private universities and colleges; eligible case by case.

## Qualification signals (what makes a lead "qualified")
A lead is QUALIFIED when we know all of: target country, university (or shortlist), course level, intake, approximate loan amount, and either admit status = admitted/applied, and the hard-eligibility checks pass.
A lead is HOT when, additionally, they have an admit, intake is within 6 months, and loan need is at least ₹15 lakh.

## Documents checklist (for PRE_SANCTION and application)
Student: PAN, Aadhaar, passport, 10th/12th/UG marksheets, admit letter or application proof, test scores (GRE/GMAT/IELTS/TOEFL if available).
Co-applicant: PAN, Aadhaar, last 3 months salary slips or 2 years ITR (self-employed), 6 months bank statement.

## Typical sales journey
1. Lead arrives (website form, counselling partner, webinar, referral).
2. First conversation: understand plans, admit status, budget gap.
3. Eligibility check and indicative quote.
4. Objection handling, comparison with bank / other lenders.
5. Application started + documents uploaded → provisional sanction (conversion).
6. Final sanction → disbursement (handled by the credit team, not the agent).

## Definition of conversion used in this system
- Primary conversion: an application is created and the customer accepts the document checklist (status `application_started`), or the customer requests a provisional sanction letter.
- Secondary: a counsellor callback is booked by a qualified lead.
