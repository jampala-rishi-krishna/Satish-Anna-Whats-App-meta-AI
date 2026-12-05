# H2H evaluation — live mode

Run 2026-12-02T11:51:23 · 7 scenarios / 12 turns · 123.5 s

LLM: `nvidia` `minimaxai/minimax-m3.1-flash` · Jev enabled: True · embedder: `nvidia:nvidia/nemotron-3.5-embed-1b:1024` · WhatsApp mock: True

## Metrics

```
Intent accuracy                                            100.0% (7/7)
Action accuracy (reply/escalate/suppress/...)              100.0% (12/12)
Grounded answer accuracy                                   100.0% (5/5)
Language correctness                                       100.0% (11/11)
Lead extraction accuracy                                   100.0% (2/2)
Human handoff correctness                                  100.0% (3/3)
Unsupported facts in FINAL replies                         0 of 11 replies
Unsupported facts in RAW LLM output (caught by validator)  0 of 11 drafts
Privacy violations (asked for phone)                       0
Invented budgets on leads                                  0
Duplicate replies (incl. Meta re-delivery)                 0
Fallback rate                                              0.0% (0/11)
Rate-limited LLM calls                                     0
Pipeline errors                                            0
LLM latency                                                p50 5.6s · p95 22.0s · max 22.0s (n=11)
Jev decision latency                                       p50 0.5s · p95 1.9s · max 1.9s (n=11)
End-to-end processing                                      p50 6.6s · p95 19.6s · max 24.4s (n=12)
Webhook ack                                                p50 0.0s · p95 0.0s · max 0.0s (n=12)
```

## Pass rate by language

| Language | Turns passing |
|---|---|
| en | 100.0% (8/8) |
| hi-Latn | 100.0% (2/2) |
| te | 100.0% (2/2) |

## Pass rate by category

| Category | Turns passing |
|---|---|
| branch_info | 100.0% (2/2) |
| human_takeover | 100.0% (3/3) |
| multi_turn | 100.0% (5/5) |
| services | 100.0% (1/1) |
| wholesale | 100.0% (1/1) |

## Failed turns (0)

