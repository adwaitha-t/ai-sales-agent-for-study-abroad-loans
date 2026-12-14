# 2. System architecture

```mermaid
flowchart LR
  subgraph Channels
    W[Web chat + voice<br/>browser STT/TTS]
    WA[WhatsApp / SMS webhook<br/>/api/inbound/whatsapp]
    EM[Email webhook<br/>/api/inbound/email]
    F[Lead forms / CRM / partners<br/>POST /api/leads]
  end
  subgraph App["FastAPI service (single container)"]
    AG[Agent loop<br/>app/agent.py]
    GR[Guardrails<br/>app/guardrails.py]
    TL[Tools / business rules<br/>app/tools.py]
    KB[(Knowledge base<br/>BM25 retrieval)]
    AN[Analyst<br/>app/analyst.py]
    FU[Follow-up engine<br/>app/followups.py]
    RP[Reporting<br/>app/reports.py]
    LR[Learning loop<br/>app/learning.py]
    SC[Scheduler thread]
    OB[Outbox / delivery<br/>app/channels.py]
  end
  DB[(SQLite<br/>leads, messages, transcripts,<br/>tool_calls, llm_calls, events,<br/>flags, lessons, reports)]
  C1[gemini-3.8-flash<br/>agent]
  C2[gemini-3.6-flash<br/>fallback + composer]
  C3[gemini-3.5-flash-lite<br/>analysis]
  W & WA & EM --> AG
  F --> AG
  AG <--> C1
  AG -. failover .-> C2
  AG --> GR --> AG
  AG --> TL --> KB
  TL --> DB
  AG --> AN --> C3
  AN --> FU
  SC --> FU --> OB
  SC --> LR
  SC --> RP --> OB
  OB --> Mgmt[Email / Slack / demo outbox]
  RP & AG & FU --> DB
```

## Request flow: one customer message
1. **Inbound** arrives on `/api/chat` (web), `/api/inbound/{channel}` (WhatsApp/SMS/email webhooks) or as a new lead on `/api/leads`.
2. **Input guardrail:** an explicit opt-out ("stop messaging me") is recorded in code *before* the model runs. A deterministic path is the right call for a compliance action.
3. **Context build:** the lead's append-only API transcript, plus a mid-conversation `system` message with fresh CRM context (profile, prior summary, open objections, agreed next step, active lessons, current IST time).
4. **Agent loop** (`app/agent.py`): Gemini with 13 tools (manual function calling), up to 8 tool rounds. Tools contain the business rules (eligibility, pricing, discounts, consent). The model decides *when* to act and the code decides *what is allowed*.
5. **Output guardrails:** every reply is checked for rates or amounts not grounded in the knowledge base or this turn's tool results, discount or approval promises, and guarantees. A high-severity hit triggers one regeneration with feedback. If that also fails, a safe reply goes out and a human is looped in. Every hit is logged as an `ai_flag`.
6. **Persist** reply, tool calls, LLM call telemetry (tokens, latency, cost, model, fallback) and funnel events.
7. **Analyst** (background, debounced): Gemini Flash-Lite with structured output (JSON schema) produces summary, disposition, intent, sentiment, objections, products, next step, follow-up recommendation, human-needed flag and lost reason. These update the CRM, rescore the lead and plan the next follow-up.

## Autonomous follow-ups
`app/followups.py`, run every minute by the scheduler thread:
- **Who:** leads with `next_followup_at <= now`, not opted out, not converted/lost/opted-out.
- **When:** the analyst recommends a delay (2–240 h). Code enforces backoff (24 h, 72 h, 7 d, 10 d, 14 d), quiet hours (09:00–21:00 IST), at most 1 per day, and an explicit commitment to the customer (callback, "message me Monday") always wins.
- **Channel:** preferred and consented channel first. Documents go by email. After 2 unanswered nudges it rotates to another consented channel.
- **Context:** the message is composed from the summary, open objections and recent transcript, and guardrail-checked.
- **Stop:** after 5 unanswered follow-ups → `lost/unresponsive`. Opt-out → never again, and queued messages are cancelled.
- **Human:** callbacks notify the counsellor queue instead of messaging the customer. Leads owned by a human get no AI outreach.

## Reporting
`compute_metrics()` is pure SQL, so every number is exact. The daily job runs after 09:00 IST with no manual step:
1. QA-audits yesterday's conversations (Gemini 4 Carbon rubric → flags + suggested lessons).
2. Generates the management report: an LLM narrative (patterns, problems, owner-tagged actions) on top of deterministic tables.
3. Delivers it to the outbox, by email to allow-listed management addresses (SMTP) and to Slack if configured. It is also viewable in the dashboard.

## Reliability design
| Failure | Behaviour |
|---|---|
| Primary model error / timeout / 429 / 5xx / refusal | SDK retries (2), then fails over to the fallback model. Logged as `llm_failover`. |
| All models down | The customer gets an honest holding reply, the lead is escalated to a human and a retry is scheduled. Nothing is lost. |
| Tool / loan-API down | The error is returned to the model as a tool error, and the prompt forbids guessing the result. The agent offers a callback or follow-up. |
| Analysis fails | Logged. The conversation is unaffected (it runs off the request path). |
| Report narrative fails | The report still ships with all computed tables. |
| Retired / unknown model ID (404) | Fails over to the next model instead of breaking. |
| Unsupported thinking level for a model | Retries once with the model's default thinking. |
| Process restart | All state is in SQLite. The scheduler resumes. Transcripts are append-only. |

The chaos switches in the admin Control room simulate the first three live.

## Prompt and caching design
- `system_instruction` and `tools` are frozen and identical for all leads and turns, so Gemini's implicit context caching can reuse the prefix.
- Per-turn dynamic context (profile, summary, lessons, time) is appended as a labelled operator note inside the user turn, never by editing `system_instruction`. Nothing earlier in a transcript is ever edited.
- Model turns are stored with their raw Gemini parts and replayed unchanged, which keeps thought signatures valid during multi-step function calling.

## Data model
`leads` (CRM record + scores + follow-up plan), `messages` (human-readable thread per channel), `transcripts` (exact API message list per lead), `tool_calls`, `llm_calls` (telemetry), `events` (funnel audit trail), `callbacks`, `applications`, `escalations`, `outbox`, `ai_flags`, `lessons`, `reports`, `settings`.

## Deployment
One Docker container (FastAPI + scheduler thread) and SQLite on a persistent disk. `render.yaml` gives a one-click Render deploy. The same image runs on Railway, Fly.io or Cloud Run with a volume.

**Why this shape for a 5-day build:** one process is the easiest thing to demo, debug live and change during the evaluation.

**Production path:**
- Postgres instead of SQLite.
- A queue worker (or cron) instead of the in-process scheduler.
- The WhatsApp Business API / an SMS gateway / SES behind `channels.send`.
- Telephony STT/TTS for voice calls.
- SSO on the admin.
- Webhooks from the loan-origination system to close the loop on sanction and disbursement.

## Why our own agent loop (manual function calling) instead of a hosted agent runtime
The agent's tools are thin functions over our own database, and every turn has to finish in a few seconds inside a chat. Running the loop in-process, with the SDK's automatic function calling turned off, gives:
- the lowest latency;
- exact control over guardrails between tool calls and the final reply;
- per-call telemetry;
- deterministic business rules.

It also keeps the agent portable: `app/llm.py` is the only provider-specific file.
