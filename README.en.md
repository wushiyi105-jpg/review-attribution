# Review Attribution (差评归因)

A merchant-side (B2B) tool: turn a month of customer reviews into an auditable **negative-review reason tree and improvement list**. It is not a customer-facing review browser.

## What it does

- **Program-owned hard facts**: cleaning (empty / too short / duplicate texts), category lexicon hits, negation suppression ("no damage" never counts as damage), star-weighted aspect impact ranking, systemic judgement (≥3 mentions and ≥20% of negatives), and median delivery-day comparison.
- **Model-owned semantics**: root cause per aspect, verbatim representative quotes, and improvement tasks with an owner and an acceptance check.

The model may not rewrite counts, shares, days or severity levels. Seven gate families block any answer that tries.

## Stage C: evidence first

The agent path is a tool-or-final planner, not a blind one-shot answer:

- 7 read-only tools: overview, aspect detail, review detail, quote pool, delivery, excluded reviews and sources.
- One decision per step, at most 5 steps: call one tool or emit `final`.
- `final` before any successful tool call is rejected.
- Confirmation replays every tool observation and compares content plus SHA-256, then re-runs all gates.
- Tampering with an observation or the output makes confirmation fail.

Different valid model responses can change which aspect is inspected first, which quote is selected,
and the improvement order and acceptance checks. Counts, shares, days, severity and P0 constraints stay fixed.

## Gates

| Gate | Blocks |
| --- | --- |
| G1 shape | summary length, field sets and per-field length limits |
| G2 coverage | attribution aspects must match program aspects exactly; 1-2 quotes and ≥1 task per aspect |
| G3 severity | systemic issues must be "high"; sporadic issues may not be "high" |
| G4 numbers | every number must trace back to hard facts |
| G5 tasks | owner whitelist; systemic issues must be P0, sporadic may not be |
| G6 quotes | quotes must be verbatim substrings of a valid negative review that actually hit that aspect |
| G7 wording | no review deletion, cash-for-reviews, fake orders, threats, harassment or absolute promises |

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

python -m review_attribution intake --input examples/review-attribution-case.json --out draft.json

export LLM_BASE_URL=https://your-endpoint/v1
export LLM_MODEL=your-model
python -m review_attribution run --input examples/review-attribution-case.json --out review.json
python -m review_attribution agent --input examples/review-attribution-case.json --out review.json
python -m review_attribution show --review RA-XXXXXXXXXXXX
python -m review_attribution settings-set --base-url https://your-endpoint/v1 --model your-model --api-key sk-...
python -m review_attribution settings-probe
uvicorn review_attribution.iface.web:app --reload
```

The web UI has seven pages: landing, workbench, detail, method, assistant, settings and reliability.
The BYOK page stores one SQLite row; the API key is sealed with a SHA-256-derived key plus a nonce and only the last four characters are shown.

## Failure behaviour

Missing model configuration, timeouts, non-2xx responses, malformed JSON, plan violations and gate failures all fail loudly; nothing is persisted and no reason tree is produced. Confirming a tree replays tool observations and re-checks its digest, refusing tampered content.

## Boundaries

- Synthetic samples only; real model quality is not evaluated here.
- CI calls a synthetic HTTP endpoint to prove protocol integration and gates, never a real key.
- Tests run in remote CI; local checks are lint plus a smoke script.

## Author

Ophelia Hartwell · GitHub @wuOphelia Hartwell105-jpg · CandiceUrbanova@outlook.com
