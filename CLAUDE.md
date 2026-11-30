# CLAUDE.md — CI Doctor

Context for Claude Code. Read this first, then `docs/PLAN.md` and `docs/ARCHITECTURE.md`.

## What this project is
CI Doctor is an AI agent that fixes failing GitHub Actions checks. When a check fails it:
1. fetches and trims the failed job's log,
2. classifies the failure (and skips flaky/infra failures),
3. reproduces the failure in a Docker sandbox,
4. asks an LLM for a small patch,
5. applies the patch and reruns the tests in the sandbox (max 3 attempts, feeding back the new error each time),
6. rejects "cheating" patches (deleted tests, added skips, weakened assertions),
7. opens a PR (or posts a diagnosis comment) — it NEVER merges by itself,
8. logs every run (error type, fixed?, attempts, time, tokens) for a stats dashboard.

Owner: R Sanjay (B.Tech CSE, VIT Vellore). This is a resume project for AI engineering internships.
Goal: real users (friends' repos) + measurable results on a public benchmark.

## Positioning (important)
GitHub Copilot, Cursor, Devin and WarpFix already offer CI autofix (mostly paid). Our angle:
- **Free and self-hosted** — runs on free LLM tiers (Gemini / Groq) or a local model via Ollama.
- **Measured** — evaluated on a public benchmark (Long Code Arena "CI builds repair" or CI-Repair-Bench) so numbers are comparable to published baselines.
- **Honest fixes** — explicit test-tampering detection, with the "cheat rate" reported.
See `docs/RESEARCH.md`.

## Constraints
- Free tools only. No paid APIs or hosting.
- Python 3.11+. Start with **Python repos using pip + pytest** only. Other languages later.
- First failure types: dependency/version errors, import errors, simple test failures, lint errors.
- The LLM provider must be pluggable (`src/ci_doctor/llm.py`): ollama, gemini, groq.
- Sandbox: Docker, with a CPU/memory limit, a timeout, and no network except during dependency install.
- Never put secrets in code. Use `.env` (see `.env.example`).

## Layout
```
src/ci_doctor/
  cli.py           # entry point: `ci-doctor fix <owner/repo> --run-id N`, `ci-doctor bench`
  config.py        # settings from env
  github_client.py # fetch failed runs, logs, open PRs/comments (PyGithub or REST)
  log_parser.py    # trim huge logs to the error-relevant part  (implemented)
  classifier.py    # failure type + "should we try?"
  sandbox.py       # Docker clone/reproduce/apply/rerun
  llm.py           # provider abstraction
  agent.py         # the repair loop (reproduce -> patch -> verify -> retry)
  guards.py        # test-tampering detection  (implemented)
  reporter.py      # PR body / comment text
  store.py         # SQLite run log for stats
tests/             # pytest
benchmark/         # dataset loaders + eval runner
docs/examples/      # example trigger workflow for a target repo
```

## Commands
```
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
ci-doctor --help
```

## Working style
- Build in the order in `docs/PLAN.md`; keep each step runnable and tested.
- Small, readable modules. Type hints. Tests for parser, classifier and guards.
- Log every agent step (prompt size, tokens, result) — the data feeds the resume metrics.
