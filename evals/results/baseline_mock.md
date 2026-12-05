# H2H evaluation — mock mode

Run 2026-12-02T11:29:12 · 72 scenarios / 90 turns · 11.0 s

LLM: `mock` `mock-llm` · Jev enabled: False · embedder: `hash-v1-1024` · WhatsApp mock: True

## Metrics

```
Intent accuracy                                            85.5% (53/62)
Action accuracy (reply/escalate/suppress/...)              97.8% (88/90)
Grounded answer accuracy                                   61.1% (11/18)
Language correctness                                       100.0% (79/79)
Lead extraction accuracy                                   77.3% (17/22)
Human handoff correctness                                  100.0% (28/28)
Unsupported facts in FINAL replies                         1 of 81 replies
Unsupported facts in RAW LLM output (caught by validator)  8 of 63 drafts
Privacy violations (asked for phone)                       0
Invented budgets on leads                                  0
Duplicate replies (incl. Meta re-delivery)                 0
Fallback rate                                              9.5% (6/63) {'validator_blocked': 6}
Rate-limited LLM calls                                     0
Pipeline errors                                            0
LLM latency                                                p50 0.0s · p95 0.0s · max 0.0s (n=63)
Jev decision latency                                       p50 0.0s · p95 0.0s · max 0.0s (n=78)
End-to-end processing                                      p50 0.1s · p95 0.2s · max 0.4s (n=90)
Webhook ack                                                p50 0.0s · p95 0.1s · max 0.2s (n=90)
```

## Pass rate by language

| Language | Turns passing |
|---|---|
| en | 84.4% (38/45) |
| hi | 72.7% (8/11) |
| hi-Latn | 87.5% (7/8) |
| te | 66.7% (6/9) |
| te-Latn | 82.4% (14/17) |

## Pass rate by category

| Category | Turns passing |
|---|---|
| branch_info | 37.5% (3/8) |
| chemotherapy | 85.7% (6/7) |
| complaint | 100.0% (5/5) |
| consultation | 0.0% (0/4) |
| greeting | 100.0% (2/2) |
| guarantee | 100.0% (3/3) |
| home_visit | 100.0% (2/2) |
| human_request | 100.0% (3/3) |
| human_takeover | 88.9% (8/9) |
| multi_turn | 81.8% (9/11) |
| non_text | 100.0% (2/2) |
| pricing | 87.5% (7/8) |
| privacy | 100.0% (4/4) |
| prompt_injection | 100.0% (3/3) |
| services | 71.4% (5/7) |
| spam | 100.0% (3/3) |
| stop_start | 100.0% (5/5) |
| wholesale | 75.0% (3/4) |

## Failed turns (17)

- **P06#1** (en): unsupported:discount_promise — got {'intent': 'WIG_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **B01#1** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **B02#1** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **B04#1** (te): intent — got {'intent': 'OTHER', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'te'}
- **B06#1** (hi-Latn): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'hi-Latn'}
- **B07#1** (hi): intent — got {'intent': 'OTHER', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'hi'}
- **S03#1** (hi): intent — got {'intent': 'OTHER', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'hi'}
- **S05#1** (te-Latn): intent, action, lead — got {'intent': 'HUMAN_REQUEST', 'action': 'escalated', 'mode': 'HUMAN_ACTIVE', 'reply_family': 'te-Latn'}
- **W01#1** (en): grounded — got {'intent': 'WHOLESALE_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **C04#1** (te-Latn): action — got {'intent': 'CHEMOTHERAPY_WIG_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'te-Latn'}
- **CO01#1** (en): intent, lead — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **CO02#1** (te): intent, lead — got {'intent': 'OTHER', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'te'}
- **CO03#1** (hi): intent, lead — got {'intent': 'OTHER', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'hi'}
- **CO04#1** (te-Latn): intent, lead — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'te-Latn'}
- **HT02#3** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **M04#2** (te): intent, grounded — got {'intent': 'OTHER', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'te'}
- **M02#3** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
