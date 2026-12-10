# 差评归因

B 端商家侧，非 C 端看评价. This repository is an independent task tool for the "电商/零售" domain, not a generic chat wrapper.

## Stage

Stage A: original repository skeleton. The runtime model path is not implemented yet. The CLI and Web entry points currently validate input, summarize deterministic facts, and emit a `model_pending` draft only. Stage B will add the real model call, confirmation, persistence, and export.

## Core model task

> 对真实评论做语义归因、选择代表引用并提出改进任务

Formal artifact: 差评原因树与改进清单

The model performs semantic judgement, evidence selection, attribution, routing, or generation. Amounts, ratios, thresholds, and eligibility are computed by code first and cannot be rewritten by the model. Missing model configuration, timeouts, invalid output, and unknown references keep an explicit failure state; they never fabricate success.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m review_attribution intake --input examples/review-attribution-case.json --out draft.json
uvicorn review_attribution.iface.web:app --reload
```

## Author

Shiyi · GitHub @wushiyi105-jpg · 18384198104
