# 5. Estimated unit economics

These are **estimates** from list prices and expected token volumes. Replace them with measured values: the dashboard and every eval run report real cost per conversation and per conversion from actual token usage. Rate used: ₹85 per USD.

## AI cost per conversation (default configuration)
Assumptions:
- A typical sales conversation has 6 customer turns.
- Each turn makes about 2 agent API calls, because of function calling.
- The frozen system instruction + tools (~4.5k tokens) are served from Gemini's implicit cache after the first call.
- History and context add about 3k uncached input tokens per call, and output is ~350 tokens including low thinking.

Prices are Gemini Developer API standard tier, Dec 2026.

| Component | Model | Per unit | Units per conversation | Cost |
|---|---|---|---|---|
| Agent call (uncached 3k × $0.75/M + cached 4.5k × $0.075/M + out 350 × $3.75/M) | gemini-3.8-flash | ≈ $0.0039 | 12 calls | ≈ $0.047 |
| Post-turn analysis (3k in, 400 out) | gemini-3.5-flash-lite | ≈ $0.0019 | 6 | ≈ $0.011 |
| Follow-up message (2k in, 150 out) | gemini-3.6-flash | ≈ $0.0021 | 2 | ≈ $0.004 |
| Nightly QA audit (9k in, 800 out) | gemini-4-carbon | ≈ $0.052 | 1 | ≈ $0.052 |
| Daily report (amortised over ~200 conversations/day) | gemini-4-carbon | ≈ $0.06/report | 1/200 | ≈ $0.0003 |
| **Total** | | | | **≈ $0.11 ≈ ₹10 per conversation** |

Notes:
- **From 1 Jan 2027** the 3.8/3.6 Flash prices double, so the agent and follow-up lines double and the total becomes ≈ $0.17 ≈ ₹14.
- The **QA audit is almost half the cost.** Sampling 20% of conversations once quality is stable brings the total to ≈ $0.07 (₹6).
- **gemini-4-hydrogen as the agent** (if the benchmark says it handles objections better) costs ≈ $0.09 for agent calls, ≈ $0.16 (₹14) in total.

Infrastructure is small by comparison: one container plus a disk is about $7–25 a month on Render, or ≈ ₹0.05 per conversation at 5,000 conversations a month.

## Cost per conversion
With an assumed 15% lead→application conversion rate (to be measured), the cost is ≈ $0.11 / 0.15 ≈ **$0.76 ≈ ₹65 per application started**.

## Value side (illustrative)
| Item | Value |
|---|---|
| Processing fee on a ₹35 lakh NC_LOAN (1%) | ₹35,000 |
| Lifetime net interest margin on ₹35 lakh (e.g. 3% NIM × ~5-year average outstanding) | several lakh rupees |
| Human counsellor cost (₹50k/month fully loaded, ~250 first conversations/month) | ≈ ₹200 per conversation |
| AI agent cost | ≈ ₹10 per conversation |

**Reading:**
- AI cost per conversation is ~20× lower than a counsellor first call.
- AI cost per application is < 1% of the processing fee alone.
- The economic case does not rest on replacing counsellors. It rests on:
  1. answering every lead within seconds, 24×7, which lifts engagement;
  2. counsellors spending their time only on escalations and hot leads, which is more applications per counsellor;
  3. consistent follow-ups on "will decide later" leads, which recovers leads that would otherwise go cold.

**Break-even:** if the agent adds even **1 extra application per ~3,500 conversations** (₹35,000 / ₹10), the AI spend pays for itself on processing fees alone.

## Levers to reduce cost further
1. Keep `system_instruction` and tools byte-identical, so implicit caching keeps hitting (already done).
2. Sample the QA audit instead of auditing 100% once quality is stable.
3. Use the Gemini Batch API (50% off) for nightly audits and reports.
4. Route by difficulty: Flash-Lite for simple FAQ turns, Flash for sales turns (measure with the benchmark).
5. Summarise long transcripts once they pass ~30 turns.
