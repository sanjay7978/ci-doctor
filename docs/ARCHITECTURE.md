# Architecture

## Flow when a check fails
1. **Trigger** — a `workflow_run` (conclusion = failure) event, or the CLI with a run ID.
2. **Fetch** — `github_client` downloads the failed job's log and the commit SHA.
3. **Trim** — `log_parser.extract_error_context()` keeps error lines, tracebacks and a few lines around them (target: under 4k tokens).
4. **Classify** — `classifier.classify()` → one of `dependency | import | test | lint | build_config | flaky_infra | unknown`.
   `flaky_infra` → comment "looks flaky, re-run" and stop.
5. **Reproduce** — `sandbox.reproduce()` clones at the SHA and runs the failing command in Docker.
   Compare error signatures; if they don't match, stop (no guessing).
6. **Repair loop** (`agent.repair()`, max 3 attempts):
   - build context: trimmed log + last-commit diff + relevant files (agent tools: read_file, grep, list_dir)
   - the LLM returns SEARCH/REPLACE edit blocks and a one-line explanation; we apply them to the
     working tree and take `git diff` as the patch (small models write invalid unified diffs)
   - `guards.check_patch()` → reject if tampering is detected
   - `sandbox.apply_and_test()` → run the failing step + the full test suite
   - pass → done; fail → append the new error to the context and retry
7. **Report** — PR with the patch + explanation, or a diagnosis comment. Never auto-merge.
8. **Log** — `store.record_run()`: repo, sha, type, attempts, fixed, cheat_rejections, tokens, seconds, model.

## Sandbox rules
- Image: `python:<version>-slim` (version from the workflow yaml / pyproject; default 3.11)
- `--cpus 2 --memory 2g`, 10-minute timeout per run
- Network only during `pip install`, then `--network none` for the tests (two-phase run)
- Mount the repo copy; never mount the host home or secrets

- Docker failures (exit 125, daemon unreachable) raise `SandboxError` and abort the run — they
  are never fed to the LLM as a test failure
- Repo credentials go to git via `GIT_CONFIG_*` env vars, never argv/logs/.git/config

## Data model (SQLite `runs` table)
id, created_at, repo, sha, run_id, failure_type, reproduced, attempts, fixed, cheat_rejections,
model, prompt_tokens, completion_tokens, seconds, pr_url, notes
