# Benchmark (Week 4)

Pick one public dataset so the numbers are comparable to published results:
- **Long Code Arena — CI builds repair** (JetBrains; available on Hugging Face under the JetBrains-Research org)
- **CI-Repair-Bench** (arXiv 2604.27148)

Steps:
1. Download into `benchmark/data/` (gitignored); keep only the Python instances.
2. `ci-doctor bench` → run each instance through the agent and record results with `store.record_run`.
3. Report: fix rate, cheat-rejection rate, attempts, tokens and time per model.
4. Ablations: log trimming on/off, retry feedback on/off.
