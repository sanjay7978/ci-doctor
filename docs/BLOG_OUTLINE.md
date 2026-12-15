# Blog post outline

**Working title:** "I built a free AI agent that fixes failing CI, and measured how often it cheats"

Target: 1,200–1,600 words, one diagram, one results table, links to the repo and the demo GIF.

1. **Hook (100 words).** A red CI check at 11 pm. Most failures are boring: a moved import,
   a version pin, a lint rule. Paid tools fix them; I wanted a free one I could measure.
2. **What it does (150).** The 8-step loop: trim log → classify → reproduce in Docker →
   LLM patch → verify → reject cheating → PR (never merge) → log every run. Diagram.
3. **Design choices that mattered (400).**
   - Reproduce before repairing: if the sandbox doesn't show the same error, stop.
   - Network only during install; tests run offline with CPU/memory limits.
   - Regression check against a baseline of already-failing tests, not "whole suite green".
   - Formatter autofix before the LLM: LLMs can't reproduce exact formatting; the
     formatter can (and it costs zero tokens).
   - Anti-tampering guards: deleted tests, added skips, weakened asserts → rejected.
4. **Measuring it (400).** Long Code Arena "CI builds repair" (JetBrains), run locally:
   scope (34/68 and why the rest are out), "fixed" = verified in the sandbox. Results
   table: fix rate, cheat rate, attempts, time, tokens, by model. Ablation: trimming
   and error feedback on/off. *(fill from `ci-doctor stats --db bench-*.db`)*
5. **What broke along the way (300).** Honest lessons:
   - Rebuilding 2024 CI environments in 2026: unpinned tools moved on (`ruff <path>`),
     fixed by installing packages as of the commit date (`uv --exclude-newer`).
   - ARM Mac vs x86 runners: old packages without ARM wheels must compile.
   - My own regression check rejected good lint fixes in jobs without pytest.
6. **Limits and next steps (150).** Python/pip/pytest only; tox/pre-commit need network;
   fix cache for repeat errors; Node.js.
7. **Try it (50).** The 4-line workflow + secret; link to the Action.
