# Prior work (checked Nov 2026)

## Products / tools that already do CI autofix
- GitHub Copilot cloud agent — one-click fix for failing Actions (Copilot Business/Enterprise), May 2026
  https://github.blog/changelog/2026-05-18-one-click-fixes-for-failing-actions-with-copilot-cloud-agent/
- Cursor CI autofix automation — https://cursor.com/workflows/autonomous-agents/ci-autofix
- Devin — GitHub Action guide — https://docs.devin.ai/use-cases/gallery/api-github-actions-ci-fix
- Elastic's in-house version with Claude Code — https://www.elastic.co/search-labs/blog/ci-pipelines-claude-ai-agent
- WarpFix (indie): log parsing → classify → fingerprint DB → LLM patch → Docker validation → PR — https://dev.to/harryroger798/warpfix-autonomous-ci-repair-for-github-actions-3ch

## Benchmarks / papers (use one of these for evaluation)
- Long Code Arena — "CI builds repair" task (JetBrains) — https://arxiv.org/abs/2406.11612
- CI-Repair-Bench (2026) — 567 real CI failures plus a reference agent — https://arxiv.org/abs/2604.27148
- PhantomRun (2026) — LLM repair of CI compilation failures, up to 45% — https://arxiv.org/abs/2602.20284
- ComBench (2026) — compilation error repair benchmark — https://arxiv.org/abs/2603.27333

## Our differentiation
1. Free and self-hosted (local 7B or free-tier API) vs. paid agents
2. Comparable numbers on a public benchmark
3. Explicit test-tampering detection and a reported cheat rate
4. Real student users and usage stats
