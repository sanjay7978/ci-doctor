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
- [x] Regression check instead of "full suite must pass" (baseline failing tests vs. after); lint fixes now run the suite too
- [x] Smoke-test Gemini with a real free-tier key  _(4/4 with gemini-2.5-flash, all in 1 attempt, median 21s; found + fixed: lint jobs without pytest made the suite check reject good fixes)_
- [ ] Smoke-test Groq (optional: second free provider for the Week 4 comparison)

## Week 3 — Make it real
- [x] `reporter.py` + `github_client`: open a PR on a new branch with the explanation; post a diagnosis comment when it can't fix
  _(`ci-doctor fix --report`; PR built with the Git Data API, only files in the verified diff; never merges)_
- [x] Package as a GitHub Action (the trigger; no server to host)  _(works end to end; tagged `v1`)_
  - [x] `action.yml` at the repo root (composite action): inputs `llm`, `api-key`, `model`, `max-attempts`; installs CI Doctor and runs `ci-doctor fix ${{ github.repository }} --run-id <failed run id>`
  - [x] Runs on the target repo's own runner (Docker is on `ubuntu-latest`), triggered by `workflow_run` with `conclusion == 'failure'`; needs `contents: write`, `pull-requests: write`, `actions: read`
  - [x] Use the built-in `GITHUB_TOKEN`; the LLM key comes from a repo secret
  - [x] Rewrite `docs/examples/ci-doctor-trigger.yml` to `uses:` the Action instead of POSTing to a webhook
  - [x] Guard against loops: skip runs on CI Doctor's own `ci-doctor/*` branches
  - [x] Test end to end on one of the test repos  _(cidoc-test-import: failing push -> CI Doctor run 50s -> [PR #1](https://github.com/sanjay7978/cidoc-test-import/pull/1), correct 1-line fix, 1 attempt, Gemini)_
  - [x] Tag `v1`
- [x] `store.py`: SQLite log of every run  _(`ci-doctor stats`; the Action uploads it as an artifact)_
- [x] Simple dashboard (Streamlit is fine): runs, fix rate, failure types, attempts, time  _(`dashboard/app.py`)_
- [ ] Onboard 3–5 friends' repos (ask first: do they use GitHub Actions?)

## Week 4 — Measure + present
- [x] `benchmark/`: load the Long Code Arena CI-builds-repair or CI-Repair-Bench subset (Python only)
  _(`ci-doctor bench`: LCA, 34/68 in scope, verified locally; packages pinned to the commit date with `uv --exclude-newer`; full python image so old packages can compile on ARM)_
- [x] Run 2–3 models (local 7B vs. Gemini/Groq free tier); record fix rate, cheat rate, tokens, time  _(Gemini full run; qwen3:8b partial, 6 cases — memory limit on this Mac)_
- [x] Ablation: with vs. without log trimming; with vs. without retry feedback  _(no-feedback partial: 9/17 cases)_
- [ ] Publish the Action to the GitHub Marketplace; README gets a 2-minute "Install" section (copy workflow + add secret)  _(release v1.1.0 is out and Marketplace-ready; ticking the Marketplace box is the owner's step)_
- [x] Update README results table, record a 60-second demo GIF, write a short blog post  _(docs/demo.gif, docs/BLOG.md; publish the post on dev.to/Medium)_
- [ ] Resume line: "Built a free, self-hosted CI repair agent with sandboxed verification; X% fix rate on N benchmark failures, 0 test-tampering patches merged, used on M real repos."

## Stretch
- "Make It Run" mode: given any repo URL, get it running in Docker and output a working Dockerfile
- Fingerprint cache of known fixes (skip the LLM for repeat errors)
- Node.js / Java support
