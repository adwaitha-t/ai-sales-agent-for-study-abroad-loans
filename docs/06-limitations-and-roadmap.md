# 6. Known limitations and improvement opportunities

## Limitations (honest list)
| Area | Limitation | Mitigation / next step |
|---|---|---|
| Product data | Rates, fees and the university list are **illustrative demo values** | Replace with the official rate card. The KB is editable live from the dashboard. |
| Channels | WhatsApp/SMS are simulated (outbox + inbound webhook). Email is sent only to allow-listed addresses. | WhatsApp Business API (Gupshup/Twilio/Meta Cloud API) behind `channels.send`, with approved templates for re-engagement outside the 24-hour window |
| Voice | Browser Web Speech API only, which is weaker on Indian accents | Telephony (Exotel/Twilio) + streaming STT (Deepgram/Whisper en-IN) + low-latency TTS. The agent loop is unchanged. |
| Scoring | Rule-based scorecard, not trained on outcomes | Train a GBM on logged features after ~1,000 closed leads and A/B test it |
| Retrieval | BM25 only. Paraphrase-heavy questions on a big KB would miss. | Hybrid BM25 + embeddings once the KB grows. Add a retrieval-miss metric to the evals. |
| Guardrails | Number grounding is regex-based. It can miss a wrong *word* claim ("no co-applicant needed") and can false-positive on unusual formats. | The nightly QA audit covers semantic errors. Add a fast LLM fact-check on replies that contain product claims. |
| Scale | SQLite + an in-process scheduler means a single instance | Postgres, a job queue/cron worker, and idempotent follow-up claims |
| Security | Admin protected by a shared token. No PII encryption at rest. | SSO/RBAC, field-level encryption for phone/email, retention policy, DPDP-Act consent records |
| Integration | No real loan-origination / CRM integration; the application is a stub upload link | Webhooks to the LOS for document receipt, sanction and disbursement to close the funnel (true conversion = disbursal) |
| Evaluation | 8 scenarios + 10 QA items is a starter set. An LLM-simulated customer is not a real customer. | Grow the set from accepted flags and real transcripts. Calibrate the judge against human labels. Shadow mode on real leads before full rollout. |
| Lessons | Lessons are appended to context and can accumulate | Periodically fold stable lessons into the prompt/tools behind an eval gate, and retire the rest |
| Multilingual | English/Hinglish only | Add Hindi and regional languages. Gemini handles them, but the evals and KB need translation. |

## Improvement opportunities (business impact first)
1. **Parent mode:** detect when a parent joins and switch the pitch to safety, repayment and tax benefit, with a shareable summary PDF.
2. **Visa-date urgency:** collect the visa interview date and prioritise follow-ups and human calls before it, using real urgency, never invented urgency.
3. **Document-upload nudges** tied to LOS status (what is missing), which is the biggest drop-off after application start.
4. **Experimentation:** A/B test follow-up timing, channel and opener copy. The engine already logs everything needed.
5. **Smart routing:** Flash-Lite for FAQ turns, Gemini 4 Carbon for negotiation and objections, a fast human for high-value leads.
6. **Counsellor copilot:** the same summaries and suggested next best action inside the counsellor's CRM view.
