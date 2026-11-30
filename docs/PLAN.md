# Build Plan (about 4 weeks)

Tick items off as you go. Every week should end with something runnable.

## Week 1 — Read failures
- [x] Set up the repo: venv, `pip install -e .[dev]`, pytest passing, push to GitHub
- [x] `github_client.py`: list failed workflow runs for a repo; download a job's log
- [x] `log_parser.py`: finish/tune the trimming on 10 real failed logs (save them to `tests/fixtures/`)
- [x] `classifier.py`: rule-based first (regexes for ImportError, ModuleNotFoundError, AssertionError, ruff/flake8, pip resolver, timeouts); add an LLM fallback later
- [x] CLI: `ci-doctor diagnose owner/repo --run-id N` prints the failure type + trimmed error
- [x] Make 2–3 test repos of your own that fail on purpose (bad import, version bump, failing test, lint error)

Test repos (private, fail on purpose; local copies in `../ci-doctor-testrepos/`):
`sanjay7978/cidoc-test-import` (ImportError), `cidoc-test-deps` (pip conflict),
`cidoc-test-logic` (failing test + ruff errors in a separate Lint workflow).

## Week 2 — Reproduce + fix loop
- [x] `sandbox.py`: clone at a commit, build a python:3.x container, install deps, run the failing command, capture output
- [x] Confirm reproduction (same error signature); stop if it can't be reproduced
- [x] `llm.py`: Ollama provider first (e.g. a Qwen2.5-Coder 7B model), then Gemini/Groq
- [x] `agent.py`: context tools (read_file, grep, last-commit diff) → patch as a unified diff → apply → rerun → retry up to 3 times
  _(LLM writes SEARCH/REPLACE blocks; git turns them into the unified diff)_
- [x] `guards.py`: wire it in; reject tampering patches
- [x] Fix your own test repos end-to-end from the CLI  _(4/4 with local qwen3:8b: import, dependency, test in 1 attempt; lint in 2)_
- [ ] Regression check instead of "full suite must pass" (baseline failing tests vs. after); lint fixes currently skip the full-suite run
- [ ] Smoke-test Gemini/Groq with real free-tier keys

## Week 3 — Make it real
- [ ] `reporter.py` + `github_client`: open a PR on a new branch with the explanation; post a diagnosis comment when it can't fix
- [ ] Trigger: the `docs/examples/ci-doctor-trigger.yml` example (workflow_run on failure), or a small FastAPI webhook
- [ ] `store.py`: SQLite log of every run
- [ ] Simple dashboard (Streamlit is fine): runs, fix rate, failure types, attempts, time
- [ ] Onboard 3–5 friends' repos (ask first: do they use GitHub Actions?)

## Week 4 — Measure + present
- [ ] `benchmark/`: load the Long Code Arena CI-builds-repair or CI-Repair-Bench subset (Python only)
- [ ] Run 2–3 models (local 7B vs. Gemini/Groq free tier); record fix rate, cheat rate, tokens, time
- [ ] Ablation: with vs. without log trimming; with vs. without retry feedback
- [ ] Update README results table, record a 60-second demo GIF, write a short blog post
- [ ] Resume line: "Built a free, self-hosted CI repair agent with sandboxed verification; X% fix rate on N benchmark failures, 0 test-tampering patches merged, used on M real repos."

## Stretch
- "Make It Run" mode: given any repo URL, get it running in Docker and output a working Dockerfile
- Fingerprint cache of known fixes (skip the LLM for repeat errors)
- Node.js / Java support
