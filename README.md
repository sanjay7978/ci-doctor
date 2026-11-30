# CI Doctor 🩺

A free, self-hosted AI agent that fixes failing GitHub Actions checks — and proves the fix works before suggesting it.

```
Failed check → trim log → classify → reproduce in Docker → LLM patch → rerun tests
                                                              ├─ pass  → open PR (human merges)
                                                              ├─ fail  → feed new error back (max 3)
                                                              └─ cheat → reject (deleted/skipped tests)
```

## Why
Copilot, Cursor and Devin do this, but they're paid. CI Doctor runs on free LLM tiers or a local model (Ollama),
and it reports its fix rate on a public benchmark, along with how often a model tried to "cheat" by tampering with tests.

## Status
🚧 Early development — see [docs/PLAN.md](docs/PLAN.md).

## Quick start
```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # add your GitHub token + LLM provider
ci-doctor fix owner/repo --run-id 123456789
```

## Results
| Metric | Value |
|---|---|
| Benchmark fix rate | _TBD_ |
| Cheat rate | _TBD_ |
| Real repos helped | _TBD_ |
| Avg time / fix | _TBD_ |
