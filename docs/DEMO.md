# 60-second demo GIF: script

Goal: show a red CI check turning into a reviewed, green fix PR, with no human typing code.
Record at 1280×720, browser zoom 110%, dark GitHub theme. Tools: macOS screen recording
(Cmd+Shift+5) → convert with `ffmpeg` or Gifski. Keep it under 60 s / 10 MB.

## Before recording
1. Use `cidoc-test-import` (public, already has `.github/workflows/ci-doctor.yml`
   and the `GEMINI_API_KEY` secret).
2. Prepare the breaking change locally but don't push yet, e.g. in `textstats/stats.py`
   change `from collections.abc import Iterable` back to `from collections import Iterable`
   (after merging PR #1), or add any import of a name that doesn't exist.
3. Open three tabs: the repo's code view, the **Actions** tab, the **Pull requests** tab.

## Shots (≈ seconds)
| # | Time | Show | Caption overlay |
|---|---|---|---|
| 1 | 0–6 | Terminal: `git commit -am "refactor" && git push` | "Push a change that breaks CI" |
| 2 | 6–14 | Actions tab: **Tests** run goes red | "CI fails: ImportError" |
| 3 | 14–22 | **CI Doctor** run starts automatically, open its log briefly | "CI Doctor wakes up on the failure" |
| 4 | 22–34 | Speed-ramp the log: `Reproduced: … signature matches`, `Fixed in 1 attempt` | "Reproduces it in a Docker sandbox, asks the LLM, verifies the patch" |
| 5 | 34–48 | Pull requests tab → new **CI Doctor:** PR → scroll the body (Cause, Verification, diff) | "Opens a PR with the cause and proof" |
| 6 | 48–56 | PR **Checks** go green (click *Approve and run* off-camera first) | "Tests pass on the fix" |
| 7 | 56–60 | Title card | "CI Doctor: free, self-hosted, never merges by itself" |

Cut the waiting (runner start-up) with jump cuts; the real end-to-end time (~1 min)
can be stated in the caption instead.
