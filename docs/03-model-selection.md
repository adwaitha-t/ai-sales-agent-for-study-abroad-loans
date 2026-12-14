# 3. Model selection and trade-offs

All models come from the **Google Gemini API** (one vendor, one key: `GEMINI_API_KEY`). Every model is configurable by environment variable. `python -m evals.benchmark` re-runs the full eval suite for each candidate and writes `docs/benchmark-results.md`, so these choices are measured, not just argued.

Prices are USD per 1M input/output tokens, Gemini Developer API standard tier, as published in Dec 2026. Gemini 3.8/3.6 Flash prices double on 1 Jan 2027.

| Job | Chosen | Why | Alternatives considered | Trade-off |
|---|---|---|---|---|
| **Conversational reasoning + tool use** (the agent) | **gemini-3.8-flash**, `thinking_level=low` ($0.75/$3.75) | Stable (not preview) model with strong function calling and fast responses at low thinking. Chat needs reply times of a few seconds. Facts come from tools and the code enforces policy, so the model mainly has to plan tool calls and talk well. | gemini-4-carbon ($4/$20: best reasoning, ~5× cost, slower); gemini-4-hydrogen ($1.50/$7.50: newer generation, 2× cost); gemini-3.5-flash-lite (cheapest, weaker on multi-step tool use and objection nuance); other vendors (second integration) | If the benchmark shows weak objection handling, switch to gemini-4-hydrogen or carbon with one env var. |
| **Fallback model** | **gemini-3.6-flash** | A different model version gives an independent failure domain for overload, retirement or safety blocks, and it is still good at tool use. A wrong or retired model ID (404) also falls through to it. | Retry the same model only (no protection from model-specific outages); a second vendor | Slight quality change during outages, which beats no answer. |
| **Analysis**: summary, disposition, intent, sentiment, objections, follow-up plan | **gemini-3.5-flash-lite** with structured output (`response_json_schema`) ($0.30/$2.50) | Runs after *every* turn, so it must be cheap and fast. The task is extraction into a fixed enum schema, and schema-constrained JSON means no parse failures. | A fine-tuned classifier (no labelled data on day 1); Flash (about 2.5× cost for marginal gain) | A little nuance traded for ≈ $0.002 per turn. The output is advisory; hard rules live in code. |
| **Follow-up message composer** | gemini-3.6-flash → 3.8 fallback | Short contextual writing. | Templates (robotic, ignore context) | — |
| **Daily management narrative** | **gemini-4-carbon**, `medium` | Runs once a day, so insight quality matters more than cost (≈ $0.05 per report). | Flash | — |
| **QA audit + eval judge** | **gemini-4-carbon**, `medium` | The judge should be stronger than the agent it grades, to avoid self-grading bias. | Same model as the agent; human-only review (doesn't scale) | The largest cost line. Sample 20% of conversations once quality is stable. |
| **Retrieval** | **BM25 over chunked markdown** (no embeddings) | The KB is about 25 chunks. Queries hit exact terms (product codes, "80E", numbers), where lexical search is precise. Zero cost, zero latency, deterministic. | Gemini embeddings + a vector DB: better for large, paraphrase-heavy KBs; adds a sync job and latency | Switch to hybrid BM25 + `gemini-embedding` when the KB grows or eval retrieval misses rise. |
| **Lead qualification / conversion prediction** | **Transparent scorecard** (`app/scoring.py`) + logistic mapping | No labelled outcomes yet, and managers must see *why* a lead is hot. Deterministic and testable. | Gradient-boosted model on CRM + conversation features; an LLM-estimated probability (uncalibrated) | Train a GBM after ~1,000 closed leads and A/B test it. |
| **Speech-to-text / text-to-speech** | **Browser Web Speech API** for the web voice demo | Free and needs no keys. Shows the voice channel end to end. | Gemini Live API (native audio) or a telephony stack (Twilio/Exotel + STT/TTS) for real phone calls | Browser STT is weaker on Indian accents. The agent loop is text-in/text-out, so it doesn't change. |

## Implementation notes specific to Gemini
- **Thought signatures:** Gemini 3+ attaches signatures to model parts during function calling. `app/llm.py` stores each model part as-is and replays it unchanged on the next request; dropping them makes the API reject the call.
- **No system role inside `contents`:** the frozen instructions go in `system_instruction`. Per-turn CRM context is added as a clearly labelled operator note inside the user turn.
- **Sampling parameters** (temperature, top_p, top_k) are not set. Newer Gemini models ignore them and plan to reject them.
- **Caching:** the system instruction and tools are byte-identical on every call, so Gemini's implicit context caching applies. `cached_content_token_count` is billed at the cached rate and tracked.

## Accuracy, latency, reliability and cost
- **Accuracy** is protected more by architecture than by model choice: facts come from tools, discount rules are code, numbers are guardrail-checked, and a stronger model audits conversations nightly.
- **Latency:** Flash at low thinking, and analysis runs off the request path. p50/p95 per turn are on the dashboard and in every eval run.
- **Reliability:** SDK retries (408/429/5xx), then failover to a different model, then a graceful holding reply plus human escalation.
- **Cost:** computed per call from real token usage, giving cost per conversation and per conversion. See `05-unit-economics.md`.

## Benchmarking
Run once `GEMINI_API_KEY` is set (a few dollars for the four default candidates):
```bash
python -m evals.benchmark --candidates gemini-3.8-flash:low gemini-3.8-flash:medium gemini-4-hydrogen:low gemini-3.5-flash-lite:low
```
The results table goes to `docs/benchmark-results.md`.

> Model IDs and prices were taken from Google's model and pricing pages on 14 Dec 2026. Gemini model names change often. If a model ID is rejected, check https://ai.google.dev/gemini-api/docs/models and set `AGENT_MODEL` etc. in `.env`.
