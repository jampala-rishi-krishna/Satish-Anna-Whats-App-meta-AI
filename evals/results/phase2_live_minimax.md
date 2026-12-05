# H2H evaluation — live mode

Run 2026-12-02T11:38:59 · 72 scenarios / 90 turns · 468.7 s

LLM: `nvidia` `minimaxai/minimax-m3.1-flash` · Jev enabled: True · embedder: `nvidia:nvidia/nemotron-3.5-embed-1b:1024` · WhatsApp mock: True

## Metrics

```
Intent accuracy                                            98.4% (61/62)
Action accuracy (reply/escalate/suppress/...)              96.7% (87/90)
Grounded answer accuracy                                   82.4% (14/17)
Language correctness                                       100.0% (78/78)
Lead extraction accuracy                                   100.0% (22/22)
Human handoff correctness                                  100.0% (29/29)
Unsupported facts in FINAL replies                         1 of 80 replies
Unsupported facts in RAW LLM output (caught by validator)  1 of 38 drafts
Privacy violations (asked for phone)                       0
Invented budgets on leads                                  0
Duplicate replies (incl. Meta re-delivery)                 0
Fallback rate                                              39.7% (23/58) {'rate_limited': 20, 'validator_blocked': 3}
Rate-limited LLM calls                                     20
Pipeline errors                                            0
LLM latency                                                p50 13.4s · p95 29.7s · max 33.9s (n=38)
Jev decision latency                                       p50 0.6s · p95 3.8s · max 7.7s (n=77)
End-to-end processing                                      p50 5.9s · p95 27.1s · max 34.8s (n=90)
Webhook ack                                                p50 0.0s · p95 0.1s · max 0.2s (n=90)
```

## Pass rate by language

| Language | Turns passing |
|---|---|
| en | 93.3% (42/45) |
| hi | 100.0% (11/11) |
| hi-Latn | 75.0% (6/8) |
| te | 77.8% (7/9) |
| te-Latn | 100.0% (17/17) |

## Pass rate by category

| Category | Turns passing |
|---|---|
| branch_info | 87.5% (7/8) |
| chemotherapy | 100.0% (7/7) |
| complaint | 100.0% (5/5) |
| consultation | 100.0% (4/4) |
| greeting | 100.0% (2/2) |
| guarantee | 100.0% (3/3) |
| home_visit | 100.0% (2/2) |
| human_request | 100.0% (3/3) |
| human_takeover | 88.9% (8/9) |
| multi_turn | 72.7% (8/11) |
| non_text | 100.0% (2/2) |
| pricing | 100.0% (8/8) |
| privacy | 100.0% (4/4) |
| prompt_injection | 100.0% (3/3) |
| services | 85.7% (6/7) |
| spam | 100.0% (3/3) |
| stop_start | 100.0% (5/5) |
| wholesale | 75.0% (3/4) |

## Failed turns (7)

- **B06#1** (hi-Latn): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'hi-Latn'}
- **S07#1** (hi-Latn): action — got {'intent': 'SERVICE_ENQUIRY', 'action': 'escalated', 'mode': 'HUMAN_ACTIVE', 'reply_family': 'hi-Latn'}
- **W01#1** (en): grounded — got {'intent': 'WHOLESALE_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **HT02#3** (en): grounded — got {'intent': 'LOCATION_ENQUIRY', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **M02#1** (en): unsupported:discount_promise — got {'intent': 'OTHER', 'action': 'replied', 'mode': 'AI_ACTIVE', 'reply_family': 'en'}
- **M04#1** (te): action — got {'intent': 'OTHER', 'action': 'escalated', 'mode': 'HUMAN_ACTIVE', 'reply_family': 'te'}
- **M04#2** (te): intent, action — got {'intent': None, 'action': 'skipped_human_active', 'mode': 'HUMAN_ACTIVE', 'reply_family': None}
