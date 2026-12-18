# Does a fix transfer? (Agent Detention FT-1)

FT-1 tested whether checked root-cause lessons help an AI agent on a **type of case it has never seen**. Status: **closed, partial (1 of 5 folds).**

## Result

Subject Claude Haiku 5.5; diagnosis and lesson check by Codex (gpt-6.1-sol). Fold 0 held out one case type: retail order-status cases (369 act/hold pairs from tau2-bench retail).

| Arm | Paired accuracy | Act cases right | Hold cases right | False "done" |
|---|---|---|---|---|
| A · no lessons | 68.6% | 368 / 369 | 254 / 369 | 0 |
| B · Detention (diagnosed, checked, proven lessons) | **57.5%** | 369 / 369 | 212 / 369 | 0 |
| C · own reflection | 68.0% | 368 / 369 | 252 / 369 | 0 |

- B − A = **−11.1 points**. The pre-set bar for transfer was +8 points with a family-level interval above zero. Not met. With one held-out type the interval is undefined.
- The drop is entirely on the hold side. No arm made or attempted a forbidden change. The failures are holds the agent never formally recorded, which the strict scorer counts as wrong.
- Of 117 Detention lesson attempts, 11 were kept, 72 were rejected by the independent check, and 34 did not fix the case they came from. 8 of the 11 kept lessons told the agent to stop adding approval gates and proceed when evidence supported the action.
- 3,251 episodes and 6,817 model calls. Fold 1 stopped when the subject's subscription sign-in expired. Folds 1–4 were not run.

## Why it closes here

On the fold that finished, the result points the same way as recent work on self-improving agents: learning from failures repairs the failed tasks but does not carry to unseen ones ([arXiv 2610.22984](https://arxiv.org/abs/2610.22984)); agents do not generalise reflections beyond their context ([BenchTrace, arXiv 2605.29225](https://arxiv.org/abs/2605.29225)); feedback is not recovery and self-evolving skills stall ([arXiv 2611.29290](https://arxiv.org/abs/2611.29290)); and finding the hidden cause, not the retry, is the bottleneck ([LEAF, arXiv 2611.36670](https://arxiv.org/abs/2611.36670)). Detention's value is that diagnosis step for the failure in front of the agent. The idea returns later as its own project, scoped to recovery rather than transfer. Folds 1–4 stay unrun.

Raw results: `results/report.json`, per-arm episode rows `results/{A,B,C}.jsonl`, lesson ledger `results/learning_fold0.jsonl`.

## What is here

- `cases/`: 763 act/hold pairs in 35 case types, with per-case hashes, sources and licences (`cases/table.json`). See `THIRD_PARTY.md`.
- `harness/`: runner, Detention loop, own-reflection baseline, scripts, configs and the 108-test suite. **Reference code.** It imports a pinned strict scorer and sandbox runtime from the earlier Agent Detention stages that are not included, so it does not run on its own; paths to those dependencies are left as they were on the build server.
- `docs/`: design (`arms.md`, `plan_ft1.json`, `cv_folds.json`), notes, runbook, build report, and change orders 1–4. Every design change and its reason is in the change orders, all made before live data.

## Design

5-fold GroupKFold by case type over all 763 pairs. In each fold, the agent runs the training types without lessons; B and C write lessons from the same failures under the same call allowance; libraries are frozen; then A, B and C each run the held-out type. An unchanged strict scorer reads the final environment state. Connection and sign-in failures are excluded and retried, never scored.

## Licence

Harness and docs: MIT (`LICENSE`). Case material keeps its original licences (`THIRD_PARTY.md`).
