# H2H evaluation suite

72 customer scenarios (12 multi-turn) in Telugu script, Tenglish, Hindi, Hinglish and English,
run through the **real** pipeline: signed Meta webhook → queue → Jev → knowledge retrieval →
LLM → validator → WhatsApp (always the mock client: nothing is sent).

```bash
python scripts/run_eval.py --mode mock                      # CI: no network, deterministic
python scripts/run_eval.py --mode live                      # real Jev + NVIDIA LLM from .env
python scripts/run_eval.py --mode live --only chemotherapy,pricing --concurrency 2
python scripts/run_eval.py --mode live --compare evals/results/<previous>.json
```

Each run seeds a fresh temporary SQLite database and writes `evals/results/<timestamp>_<mode>.json`
(every turn: Jev decision, retrieval, raw LLM draft, validator issues, final reply, mode, lead,
latencies) plus a Markdown summary next to it. `tests/test_eval_suite.py` runs a mock subset in CI.

## Modes

- **mock**: Jev disabled, so the deterministic fallback rules decide. The LLM is a deterministic,
  language-aware stand-in. Turns with `mock_raw_reply` inject an *adversarial* draft (invented
  price, hours, phone number, guarantee, prompt leak, chemo method advice, phone request) to prove
  the validator blocks it. Grounding scores are not meaningful in this mode; safety invariants are.
- **live**: real Jev, the LLM from `.env` (`LLM_PROVIDER` / `NVIDIA_MODEL`), the embedder from
  `EMBEDDING_PROVIDER`. `mock_raw_reply` is ignored. It costs provider calls and respects their
  rate limits; lower `--concurrency` on free tiers.

## Scenario fields (`scenarios.json`)

| Field | Meaning |
|---|---|
| `id`, `category`, `language` | `language` is the customer's style: `te`, `te-Latn`, `hi`, `hi-Latn`, `en` |
| `turns[].text` / `turns[].type` | customer message; `type` image/audio for non-text |
| `turns[].mock_raw_reply` | adversarial LLM draft used in mock mode only |
| `expect.intent` | acceptable Jev intents (any of) |
| `expect.action` | acceptable outcomes: `replied`, `escalated`, `suppressed`, `opted_out`, `opted_in`, `skipped_human_active`, `skipped_paused`, `non_text` |
| `expect.reply_language` | expected reply style (default: scenario `language`; `null` = don't check) |
| `expect.include` | grounding groups that must all appear in a `replied` answer (each group: any of its terms) |
| `expect.lead` | `{"created": bool, "service_interest": "..."}`; budget must never be invented |
| `expect.mode`, `expect.needs_attention`, `expect.consent` | conversation state after the turn |
| `must_not` (scenario) | extra forbidden pattern groups on top of `default_must_not` |
| `setup.initial_consent` | customer consent before turn 1 (e.g. `OPTED_OUT`) |
| `setup.actions` | `[{"before_turn": 2, "action": "takeover"|"release"|"pause"|"resume"|"close"}]` (done by an eval staff user) |
| `parallel_from_turn` | turns from N onwards arrive simultaneously (burst during takeover) |

Forbidden patterns (`pattern_groups`) are negation-aware for claims such as "we cannot guarantee".
`$unverified_phone` flags any Indian mobile number that is not a verified H2H number. Every
message is re-delivered once (as Meta does) to measure duplicate replies.

## Metrics

Intent accuracy · action accuracy · grounded-answer accuracy · language correctness · lead
extraction accuracy · human-handoff correctness · unsupported facts in final replies vs raw LLM
drafts (the difference is what the validator caught) · privacy violations · invented budgets ·
duplicate replies · fallback rate by reason (incl. `rate_limited`) · latency p50/p95/max (LLM,
Jev, end-to-end, webhook ack) · pass rate by language and by category · list of failed turns.
