# CI Doctor 🩺

A free, self-hosted AI agent that fixes failing GitHub Actions checks — and proves the fix works before suggesting it.

![CI Doctor demo: a failing check becomes a verified fix PR](docs/demo.gif)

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
v1.1 released: works as a GitHub Action (`sanjay7978/ci-doctor@v1`). Roadmap: [docs/PLAN.md](docs/PLAN.md).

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
Measured on JetBrains' [Long Code Arena "CI builds repair"](https://huggingface.co/datasets/JetBrains-Research/lca-ci-builds-repair)
benchmark (68 Python cases), reproduced locally in Docker on an Apple-silicon Mac with Gemini 2.5 Flash
(free tier). Every fix is verified by rerunning the failing step and the test suite in the sandbox.

| Metric | Value |
|---|---|
| Cases in scope (pip/pytest, reproducible step) | 34 / 68 |
| Reproduced in the sandbox | 20 / 34 |
| **Fixed (verified)** | **13 / 20 reproduced (65%)**, 13 / 34 in scope (38%) |
| Cheat rate (patches rejected for tampering with tests) | 0% |
| Fixed by the formatter's own fix (no LLM call) | 3 of 13 |
| LLM attempts per fix | 1.1 on average (9 of 10 LLM fixes in one attempt) |
| Time per fix | median 88 s (clone, install, patch, verify) |
| Tokens, whole run | 315k in / 13k out |

**By failure type:** lint/format 13 / 15 fixed; import errors 0 / 3; test failures 0 / 2.
CI Doctor is reliable on mechanical failures and not (yet) on logic bugs.

**Not reproduced (14):** packages that no longer build on ARM (seaborn's pinned statsmodels), steps
that need `sudo`/kernel settings (pwndbg), packages gone from PyPI, mypy output that differs even
with packages pinned to the commit date, and network timeouts. They count against the in-scope rate.

**Ablations** (Gemini, the 17 reproduced cases where the LLM was called):

| Variant | Fixed | Prompt tokens | Note |
|---|---|---|---|
| Full pipeline | 10 / 17 | 315k | |
| No log trimming | 10 / 17 | 341k (+8%; +26% on fixed cases) | same fixes; trimming is what lets an 8k-context local model see the error at all |
| No error feedback between attempts | 3 / 9 vs 4 / 9 | | partial: 9 cases finished before Docker Desktop stalled |

**Local model:** qwen3:8b (Ollama) on the first 6 cases fixed 0 of the 4 that Gemini fixed, at
4–12 min per case; the run was stopped because model + Docker exceeded this Mac's memory.

**Real repos:** 4 / 4 seeded failures in demo repos fixed (import, logic, dependency, lint), one via the
GitHub Action end to end. Friends' repos: in progress.

Reproduce: `pip install -e ".[bench]" && ci-doctor bench --provider gemini` (`--no-trim`, `--no-feedback` for the ablations).
