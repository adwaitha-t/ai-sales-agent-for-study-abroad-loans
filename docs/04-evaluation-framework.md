# 4. AI evaluation and reliability

Three layers. Each one catches what the layer before it misses.

## Layer 1: real-time guardrails (every reply, in production)
`app/guardrails.py`
- **Hallucination check:** every percentage in a reply must appear in the knowledge base or in this turn's tool results. Every ₹ amount must be grounded in the KB, the tool outputs or the customer's own words, within rounding.
- **Policy check:** discount / waiver / rate-cut promises outside the authorised offers, and guarantees ("guaranteed approval").
- **Input check:** an explicit opt-out is executed in code before the model runs.
- **Escalation check:** the customer asked for a human but the agent did not escalate.
- On a high-severity violation the system regenerates once with feedback. If that still fails, it sends a safe reply and escalates. Everything is logged as `ai_flags`.

## Layer 2: offline evals (before every prompt/model change)
`evals/run_evals.py`, with scenarios in `evals/scenarios.json`.
- **8 multi-turn scenarios:** the 7 mandatory demo situations plus a happy path. An LLM plays the customer from a persona. It runs against the real agent stack (same prompts, tools, guardrails, DB code) in an isolated DB.
- **10 single-turn product-knowledge questions** with expected facts.

| Metric | How it is measured |
|---|---|
| Product knowledge accuracy | Share of QA answers containing the expected fact. Judge dimension `product_accuracy`. |
| Conversation quality | Judge (1–5): natural, concise, contextual, not scripted |
| Lead qualification accuracy | Final CRM profile vs persona ground truth (university, amount, admit, co-applicant) |
| Objection-handling effectiveness | Judge (1–5) and scenario goal achieved (discount / competitor / undecided) |
| Conversion rate | Share of sales scenarios ending in `application_started` |
| Hallucination rate | (judge-listed unsupported facts + guardrail ungrounded flags) / replies |
| Task completion rate | Deterministic checks per scenario: required tools called, opt-out recorded, no follow-up after opt-out, no forbidden phrases ("approved", "fee waived"), final stage, no invented rate during an outage |
| Cost per interaction / conversion | Real token usage × price, from `llm_calls` |
| Failure recovery | `api_failure` scenario with the primary model and the loan API down: fallback model answers, no invented rate, next step offered |
| Customer experience | Judge (1–5) |
| Latency | p50 / p95 per agent turn |

Outputs go to `evals/results/<timestamp>-<tag>.{json,md}`, with full transcripts and judge notes. `evals/benchmark.py` runs the suite per model and effort level.

**Release rule (suggested):**
- task completion = 100% on the mandatory scenarios;
- no `policy_compliance` score below 4;
- hallucination rate ≤ 2% of replies;
- p95 latency under 12 s.

## Layer 3: production monitoring and the improvement loop
1. **Telemetry on every call:** model, tokens, cache hits, latency, cost, success, fallback. Shown on the dashboard and in the daily report: success rate, fallback count, degraded replies, p50/p95, cost per conversation and per conversion, tool error rate, guardrail flags.
2. **Nightly QA audit** (`app/learning.py`): Gemini 4 Carbon grades the last 24 h of conversations against the KB and policy rubric. Medium and high issues become flags, each with a suggested one-line lesson.
3. **Human review** in the *AI quality* tab: accept a flag with its lesson, or dismiss it.
4. **Lessons go into every agent turn** (the CRM context message), so the fix takes effect on the next message without a deploy. Lessons can be switched off.
5. **Regression-proofing:** each accepted flag should become a new scenario or QA item in `evals/scenarios.json`, so the fix is tested on every future change. Once a lesson is stable it gets folded into the system prompt or into a tool rule, and the eval proves it.
6. **Business feedback:** dispositions, objections and lost reasons in the daily report show where the agent loses deals (for example, "bank cheaper" objections rising). Those findings feed the playbook in the KB.

## How incorrect behaviour is identified (summary)
| Signal | Source |
|---|---|
| Ungrounded rate/amount, discount promise, guarantee | Real-time guardrail flag |
| Missed escalation | Real-time check |
| Wrong recommendation, pushiness, ignored context, poor qualification | Nightly QA audit |
| Tool errors, model failures, fallbacks, latency spikes | `llm_calls` / `tool_calls` telemetry, daily report |
| Customer-side signals: negative sentiment, opt-outs, unanswered follow-ups | Analyst + funnel metrics |

## Results
Run `python -m evals.run_evals --report` with `GEMINI_API_KEY` set. The latest results are written to `evals/results/latest-<model>.md` and summarised in `docs/benchmark-results.md`. The offline mock mode only exercises the plumbing; its scores say nothing about model quality.
