# Review Attribution (差评归因)

A merchant-side (B2B) tool: turn a month of customer reviews into an auditable **negative-review reason tree and improvement list**. It is not a customer-facing review browser.

## What it does

- **Program-owned hard facts**: cleaning (empty / too short / duplicate texts), category lexicon hits, negation suppression ("no damage" never counts as damage), star-weighted aspect impact ranking, systemic judgement (≥3 mentions and ≥20% of negatives), and median delivery-day comparison.
- **Model-owned semantics**: root cause per aspect, verbatim representative quotes, and improvement tasks with an owner and an acceptance check.

The model may not rewrite counts, shares, days or severity levels. Seven gate families block any answer that tries.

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
python -m review_attribution show --review RA-XXXXXXXXXXXX
uvicorn review_attribution.iface.web:app --reload
```

## Failure behaviour

Missing model configuration, timeouts, non-2xx responses, malformed JSON and gate failures all fail loudly; nothing is persisted and no reason tree is produced. Confirming a tree re-checks its digest and refuses tampered content.

## Boundaries

- Synthetic samples only; real model quality is not evaluated here.
- CI calls a synthetic HTTP endpoint to prove protocol integration and gates, never a real key.
- Tests run in remote CI; local checks are lint plus a smoke script.

## Author

shiyi · GitHub @wushiyi105-jpg · 18384198104
