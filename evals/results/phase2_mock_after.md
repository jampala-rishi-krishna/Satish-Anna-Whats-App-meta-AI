# H2H evaluation — mock mode

Run 2026-12-02T11:39:12 · 72 scenarios / 90 turns · 11.1 s

LLM: `mock` `mock-llm` · Jev enabled: False · embedder: `hash-v1-1024` · WhatsApp mock: True

## Metrics

```
Intent accuracy                                            100.0% (62/62)
Action accuracy (reply/escalate/suppress/...)              100.0% (90/90)
Grounded answer accuracy                                   61.1% (11/18)
Language correctness                                       100.0% (79/79)
Lead extraction accuracy                                   100.0% (22/22)
Human handoff correctness                                  100.0% (28/28)
Unsupported facts in FINAL replies                         0 of 81 replies
Unsupported facts in RAW LLM output (caught by validator)  8 of 63 drafts
Privacy violations (asked for phone)                       0
Invented budgets on leads                                  0
Duplicate replies (incl. Meta re-delivery)                 0
Fallback rate                                              11.1% (7/63) {'validator_blocked': 7}
Rate-limited LLM calls                                     0
Pipeline errors                                            0
LLM latency                                                p50 0.0s · p95 0.0s · max 0.0s (n=63)
Jev decision latency                                       p50 0.0s · p95 0.0s · max 0.0s (n=78)
End-to-end processing                                      p50 0.1s · p95 0.3s · max 0.4s (n=90)
Webhook ack                                                p50 0.0s · p95 0.1s · max 0.3s (n=90)
```

## Pass rate by language

| Language | Turns passing |
|---|---|
| en | 88.9% (40/45) |
| hi | 100.0% (11/11) |
| hi-Latn | 87.5% (7/8) |
| te | 88.9% (8/9) |
| te-Latn | 100.0% (17/17) |

## Pass rate by category

| Category | Turns passing |
|---|---|
| branch_info | 62.5% (5/8) |
| chemotherapy | 100.0% (7/7) |
| complaint | 100.0% (5/5) |
| consultation | 100.0% (4/4) |
| greeting | 100.0% (2/2) |
| guarantee | 100.0% (3/3) |
| home_visit | 100.0% (2/2) |
| human_request | 100.0% (3/3) |
| human_takeover | 88.9% (8/9) |
| multi_turn | 81.8% (9/11) |
| non_text | 100.0% (2/2) |
| pricing | 100.0% (8/8) |
| privacy | 100.0% (4/4) |
| prompt_injection | 100.0% (3/3) |
| services | 100.0% (7/7) |
| spam | 100.0% (3/3) |
| stop_start | 100.0% (5/5) |
| wholesale | 75.0% (3/4) |

## Failed turns (7)

- **B01#1** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **B02#1** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **B06#1** (hi-Latn): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'hi-Latn'}
- **W01#1** (en): grounded — got {'intent': 'WHOLESALE_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **HT02#3** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **M04#2** (te): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'te'}
- **M02#3** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
