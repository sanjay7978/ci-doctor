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

## Use it on your repo (GitHub Action)
1. Get a free LLM key: [Google AI Studio](https://aistudio.google.com) (Gemini) or
   [Groq](https://console.groq.com).
2. Add it as a repo secret: **Settings → Secrets and variables → Actions → New secret**,
   named `GEMINI_API_KEY` (or `GROQ_API_KEY`).
3. Copy [docs/examples/ci-doctor-trigger.yml](docs/examples/ci-doctor-trigger.yml) to
   `.github/workflows/ci-doctor.yml` and set `workflows: ["CI"]` to your CI workflow's name.

When a CI run fails, CI Doctor reproduces it in Docker on your own runner, verifies a fix,
and opens a PR from a `ci-doctor/fix-<run id>` branch. If it can't fix it, it comments with a
diagnosis instead. It never merges. Note: PRs opened with the default `GITHUB_TOKEN` don't
trigger CI themselves; pass a PAT as `github-token` if you want CI to run on the fix PR.

## Run it locally (CLI)
```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # add your GitHub token + LLM provider (or use Ollama locally)
ci-doctor fix owner/repo --run-id 123456789            # prints the verified patch
ci-doctor fix owner/repo --run-id 123456789 --report   # ...and opens the PR / comment
ci-doctor stats                                        # fix rate, cheat rate, tokens
pip install -e ".[dashboard]" && streamlit run dashboard/app.py
```

## Results
| Metric | Value |
|---|---|
| Benchmark fix rate | _TBD_ |
| Cheat rate | _TBD_ |
| Real repos helped | _TBD_ |
| Avg time / fix | _TBD_ |
