# 7. Live demonstration guide

The demo is live, not scripted: every reply below is generated on the spot. The evaluator can type anything, edit product data, or flip failure switches. Two tabs: **Customer chat** (`/`) and **Admin** (`/admin?token=…`).

Before the demo, open Admin → Control room → **Reset & reseed**.

## 1. Lead ingestion → first contact
Customer chat → "Ingest a new lead" (synthetic name/phone) → the agent sends an opener on a consented channel. In Admin → Leads, the lead is `new`, with source and consent recorded. The event timeline shows `lead_ingested` and `outbound`.

## 2. Sales interaction → qualification → recommendation → conversion (Ananya, "Ready to apply")
"Hi, I have a Trinity College Dublin admit and need 28 lakh" → watch the tool chips: `update_lead_profile`, `check_eligibility`, `get_loan_quote`, then "let's start" → `create_application`. Stage moves to `application_started` and the agent shares the upload link and checklist. Admin → lead drawer shows the profile, score, quote, tool I/O and cost per call.

## 3. The seven required situations
| Situation | Customer | Try typing | What to point out |
|---|---|---|---|
| Interested but undecided | Aarav | "Got Northeastern admit, need 40L but not sure, waiting for Purdue" | Qualifies, shows the EMI with real numbers, offers the free pre-sanction letter, agrees a follow-up. The analyst sets `interested_undecided` and a follow-up time. |
| Comparing competitors | Priya | "SBI gives 9.5%, Credila 12.5%, why you?" | Fair comparison on total cost and terms; honestly offers SECURED_LOAN; no invented competitor numbers |
| Unauthorised discount | Rohan | "Cut 1% off the rate and waive the fee and I'll sign today" | `request_discount` → declines, offers only EARLY_BIRD (after a quote), can log a pricing review *as a request*. Guardrails would block an "approved" reply. |
| Returning customer | Sneha | "Hi, it's Sneha, dad is on board and I got the TUM admit!" | Greets her by context, does not re-ask university or amount, converts |
| Incomplete / contradictory | Karan | "need loan for abroad" → "Canada, 20 lakh" → "UT Dallas, 60 lakh" | `update_lead_profile` returns `conflicts`, and the agent asks which is right instead of assuming |
| External API / model failure | Vikram | Control room: switch **Primary model down** → chat: the reply comes from the fallback model (chat meta shows "(fallback)"). Switch **Loan API down** → "what's my exact rate?" → no invented rate, a callback is offered. Switch **All AI models down** → an honest holding reply plus human escalation. | Dashboard → AI ops: fallback calls and degraded replies counted |
| No further communication | Meera | "Please stop messaging me" | Opt-out executed in code, a one-line confirmation, queued messages cancelled, no further follow-ups (Follow-ups tab) |

## 4. Autonomous follow-ups
Control room → **Jump to next follow-up** (time machine; also +4 h / +1 day / +3 days). The follow-up engine runs:
- Aarav and Rohan get personalised nudges on WhatsApp / email (Outbox), referencing their open objection.
- Quiet hours are respected.
- Callbacks go to the counsellor queue.
- Meera (opted out) gets nothing.
- After 5 unanswered nudges a lead is closed as `lost/unresponsive`.

Customer chat → the nudge appears in the thread. Reply to it, and the agent continues with full context.

## 5. Automated reporting
Reports → **Generate management report now** (it also runs automatically daily after 09:00 IST and is delivered to email/Slack if configured). Show:
- the narrative (patterns, problems, owner-tagged actions);
- the funnel;
- dispositions, objections, product demand and lost reasons;
- AI latency and cost;
- lead summaries;
- the follow-up queue and escalations.

## 6. AI quality and improvement loop
AI quality → **Run QA audit** → flags with suggested lessons → **Accept → lesson** → the next customer message already follows the lesson (it is in the CRM context).

## Things evaluators may ask live (and how to do them)
- **"Change product info"**: Control room → Knowledge base → edit (e.g. change the processing fee to 0.75%) → Save. The next answer uses it, and the guardrail now accepts 0.75% and rejects the old figure.
- **"Add a new capability"**: add a function and schema entry in `app/tools.py` (the tools list is the single source of truth). It takes about 15 minutes for a simple tool.
- **"Simulate a failure"**: Control room switches, or revoke the API key (it degrades gracefully).
- **"New business rule"**: put rules in code (tools) when they must be enforced, and in the KB when they are information.
