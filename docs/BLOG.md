# I built a free AI agent that fixes failing CI, and measured how often it cheats

![CI Doctor demo](demo.gif)

Most red CI checks are boring. An import moved in a new Python version, a dependency
released a breaking change, a linter added a rule, someone forgot to run the formatter.
GitHub Copilot, Cursor and Devin can fix these for you, but they are paid, closed, and
don't publish how often their fixes are right. I wanted something I could run for free,
host myself, and measure. So I built **CI Doctor**, and then I ran it against a public
benchmark to see how good it actually is.

Repo: [github.com/sanjay7978/ci-doctor](https://github.com/sanjay7978/ci-doctor)

## What it does

When a GitHub Actions check fails, CI Doctor runs this loop:

```
Failed check → trim log → classify → reproduce in Docker → LLM patch → rerun tests
                                                              ├─ pass  → open PR (human merges)
                                                              ├─ fail  → feed new error back (max 3)
                                                              └─ cheat → reject (deleted/skipped tests)
```

1. Fetch the failed job's log and trim it to the part around the error.
2. Classify the failure (lint, import, dependency, test) and skip ones that look flaky or
   like infrastructure problems.
3. Reproduce the failing step in a Docker sandbox.
4. Ask an LLM for a small patch.
5. Apply it, rerun the step and the test suite, and feed the new error back if it still
   fails (up to 3 attempts).
6. Reject patches that "fix" CI by tampering with tests.
7. Open a pull request with the cause and the verification. **It never merges.**
8. Log every run (type, fixed or not, attempts, time, tokens) for a stats dashboard.

It ships as a GitHub Action, so it runs on your own runner with your own free LLM key
(Gemini or Groq), or on your laptop with a local model through Ollama.

## Design choices that mattered

**Reproduce before repairing.** If the sandbox doesn't show the same error CI showed, CI
Doctor stops instead of guessing. Each error gets a short fingerprint (the exception line,
the lint rule codes, the formatter that complained) and the fingerprints have to match. This
single rule removes a whole class of confident-but-wrong fixes for failures that only happen
on CI.

**Network only during install.** The sandbox installs dependencies with network access, saves
that as an image, then runs the tests with `--network none`, a CPU and memory limit and a
timeout. A patch can't download anything or phone home while it is being verified.

**"No new failures", not "everything green".** Real projects often have tests that already fail.
So CI Doctor records which tests fail *before* the patch and only rejects a patch that breaks
tests that used to pass.

**Let the formatter fix formatting.** LLMs are bad at reproducing a formatter's exact output:
one space off and the check still fails. If the failing step is `ruff format --check`,
`black --check`, `isort --check` or `yapf --diff`, CI Doctor first runs the formatter's own fix
mode. It costs zero tokens and is right by definition.

**Catch cheating.** The easiest way to turn CI green is to delete the failing test, add
`@pytest.mark.skip`, or weaken an assertion. Guards check every patch for removed tests,
new skips/xfails and weakened asserts, and reject it. The "cheat rate" is reported next to the
fix rate.

## Measuring it

I used JetBrains' **Long Code Arena "CI builds repair"** dataset: real failed GitHub Actions
runs from open-source Python projects, with the commit that broke them. I ran it locally
in Docker on an Apple-silicon MacBook, with Gemini 2.5 Flash on the free tier.

Of the 68 Python cases, 34 are in scope. The rest fail in a `uses:` action step, need tox, nox
or pre-commit (which download their own environments), or are failure types CI Doctor doesn't
attempt. A case only counts as fixed if the patched code passes the failing step **and** the test
suite in the sandbox.

| Metric | Result |
|---|---|
| Reproduced in the sandbox | 20 / 34 |
| **Fixed (verified)** | **13 / 20 reproduced (65%)**, 13 / 34 in scope (38%) |
| Cheat rate | 0% |
| Fixed by the formatter alone (no LLM) | 3 of 13 |
| LLM attempts per fix | 1.1 (9 of 10 LLM fixes on the first try) |
| Median time per fix | 88 s (clone, install, patch, verify) |
| Tokens for the whole run | 315k in / 13k out |

By type, the picture is clear: **lint and formatting 13 / 15, import errors 0 / 3, test
failures 0 / 2.** CI Doctor is reliable on mechanical failures and not yet on logic bugs.

**Ablations.** On the 17 cases where the LLM was called:

- **Without log trimming**, Gemini fixed the same 10 cases but used 8% more prompt tokens
  (26% more on the cases it fixed), and one log alone was 48k tokens. With a 1M-token model
  trimming barely changes the result; its real job is to make the error fit in the 8k context
  of a local model.
- **Without error feedback** between attempts, 3 of 9 were fixed against 4 of 9 with feedback.
  That's one case; the sample is too small to claim much.

**Local model.** qwen3:8b through Ollama fixed none of the 4 cases Gemini fixed in the first
6, and took 4–12 minutes per case. I stopped that run: an 8B model plus Docker builds was
more than this laptop's memory could hold.

## What broke along the way

**Rebuilding 2023 CI in 2026.** Unpinned tools move on. A case that failed on a ruff lint rule
in December 2023 failed differently today because newer ruff rejected the old command-line syntax. The fix was to
install packages *as they existed on the commit date*, using `uv pip install --exclude-newer
<date>`, with plain pip as a fallback.

**My fingerprints were too strict.** In the first full run, 20 of 34 cases "didn't reproduce".
Many actually did: `yapf --diff` and `isort --check` print a diff, not an error line, so CI's
log had no fingerprint to match. Teaching the fingerprinting about formatter output, and pinning
the default install to the commit date as well, took the benchmark from 9 to 13 fixes. The lesson:
check your *own* "not reproduced" bucket before blaming the model.

**ARM laptops vs x86 runners.** Old packages without ARM wheels have to compile from source.
Some, like seaborn's pinned statsmodels (a Cython build), never compiled here. Those cases are reported as not reproduced.

**My own safety check rejected good fixes.** A lint job's environment often has no pytest,
so "run the test suite" failed and the regression check blocked perfectly good lint fixes. Now
the suite check is skipped when there is no suite, and says so.

**Disks fill up.** A local model and repeated multi-gigabyte installs filled the laptop's disk
through swap, and Docker Desktop froze mid-run. The benchmark now stops cleanly when free space
drops below 5 GB.

## Limits and next steps

- Python with pip and pytest only; poetry/uv projects and other languages are next.
- tox, nox and pre-commit steps are out of scope because they need the network at test time.
- Logic bugs are the weak spot. The next step is to give the model the failing test's source and
  the related code, not just the log.
- A cache of past fixes for repeated errors would save tokens.

## Try it

1. Get a free Gemini key from [Google AI Studio](https://aistudio.google.com).
2. Add it as a repository secret named `GEMINI_API_KEY`.
3. Copy [the trigger workflow](https://github.com/sanjay7978/ci-doctor/blob/main/docs/examples/ci-doctor-trigger.yml)
   to `.github/workflows/ci-doctor.yml` and set it to your CI workflow's name.

```yaml
- uses: sanjay7978/ci-doctor@v1
  with:
    llm: gemini
    api-key: ${{ secrets.GEMINI_API_KEY }}
```

The next time CI fails on something mechanical, you get a pull request with the cause, the
fix and the proof. You still decide whether to merge it.
