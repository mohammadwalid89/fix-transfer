# FT-1 runbook — Change order 4

The active design is five-fold grouped cross-validation over all **763 pairs / 35 template families** in `cv_folds.json`. The old `split.json`, salts and physical `cases/dev` / `cases/holdout` paths remain unchanged for lineage and regression tests; they do not select CV training or test membership. This runbook supersedes the archived change-order-2 runbook in `artifacts/RUNBOOK_change_order_2.md`.

Change order 4 enables one final live run of the unchanged Change order 3 design. Mohammad's approvals were Dec 16, 2026 15:28 PKT (overnight only) and Dec 17, 2026 12:59 PKT; the lead records them. This build performs local verification only: no live data or model evidence exists.

**Disclosed deviation:** the engine's sealed-holdout lifecycle does not fit grouped CV. Authorized live `folds` requires neither a rengine run nor a holdout unlock. Integrity rests on fold isolation (lessons only from the other folds), fixed fold order, append-only journals and the unchanged strict scorer. The old single-split live commands remain disabled; do not use their registration/seal/unlock sequence for CV.

`configs/cv_live.json` uses the existing Claude subscription CLI adapter (`claude`, model `claude-haiku-5-5`) for the subject and Stage B's separate OpenAI Codex adapters (`gpt-6`) for RCA and checker. All Stage B caps, seeds and scorer semantics are copied unchanged; `max_folds` is 5. The absolute deadline is `stop_at_utc: 2026-12-18T07:15:00Z` (12:15 PKT). Folds always run in order 0–4, stopping at completion, the first hard cap, INFRA (including auth/usage limits), or the deadline. The deadline is checked before each pending fold, new episode and call; a CLI's in-flight timeout is bounded by the remaining time, and late replies cannot be scored. Completed primary folds remain valid on a mid-fold stop. The live report is `PARTIAL_CV_LIVE` until full coverage completes, with completed/pending folds and reported/planned pairs; mock labels retain their existing meanings.

Emit the unsigned request for the lead:

```bash
python3 -B scripts/approval_request.py --config configs/cv_live.json --out approval_request_cv_live.json
```

The lead records the approvals and fills `approved_by: "Mohammad"` in the copy made as `owner_authorization.json`; the builder does not sign or create that file. `authorize()` requires `allow_live: true`, `stage: "B"`, that owner name, and matching SHA-256 hashes of the **exact config file bytes** and `plan_ft1.json` on disk, before constructing any adapter. The unsigned request cannot authorize execution. The default legacy Stage B request retains its canonical JSON hash format for regression compatibility; use the explicit CV request above for this run.

One command for the live run, after the lead supplies the recorded authorization:

```bash
python3 -B -m runner.cli folds --config configs/cv_live.json --out artifacts/cv_live --authorization owner_authorization.json
```

One command to resume the same run after recovering an auth/usage-limit stop:

```bash
python3 -B -m runner.cli folds --config configs/cv_live.json --out artifacts/cv_live --authorization owner_authorization.json --resume-usage-limit
```

For a per-run cap or other transient INFRA, rerun the initial command. Resume rechecks authorization and reuses completed work without resetting lifetime caps. Neither resume command extends the absolute deadline; once it passes, the run stops cleanly again. Changing the config invalidates authorization and the run binding.

Run all five fixture folds in their predetermined order, under the checked-in caps, with one command from the study directory:

```bash
python3 -B -m runner.cli cv-mock-e2e --config configs/cv_mock.json --out artifacts/cv_review
```

`folds` also supports this fixture config; `cv-mock-e2e` always forbids live transports. The fixture config selects one pair per family (35 pairs total), by sorted metadata before any scoring, to keep verification small. It retains all 35 families and the full 763-pair manifest. `FIXTURE_CV_MOCK` is explicitly incomplete study coverage, even after all five fixture folds complete. The separate legacy `mock-e2e` command is preserved solely for the unchanged regression suite.

For a concrete two-fold partial result, use:

```bash
python3 -B -m runner.cli folds --config configs/cv_mock_partial.json --out artifacts/cv_partial_review
```

The first invocation completes folds 0 and 1, writes `PARTIAL_CV_MOCK`, and exits 3 with `MAX_FOLDS_PER_RUN`. Rerunning the **identical command** processes folds 2 and 3; a third invocation completes fold 4. The full fixture then exits 0. `max_folds` counts newly completed folds in each invocation; already completed folds are reused. Fold order is always `[0,1,2,3,4]`, never chosen by results. Do not edit config or cap values inside an existing run; config/partition bindings reject changes.

For an offline run over every one of the 763 pairs, make a new local config before starting: copy `configs/cv_mock.json`, remove `cv_mock_pairs_per_family`, and choose lifetime limits large enough for the table below. Use a fresh output directory. The same folds command and reporting code apply. The checked-in small fixture is intentionally not a full-catalog experiment.

| Limit | Small mock proposal | Unsigned Stage B proposal | Behavior |
|---|---:|---:|---|
| `max_folds` | 5 (partial config: 2) | 5 | Newly completed folds per invocation |
| `max_calls_per_run` | 20,000 | 20,000 | Every adapter role; resets each invocation |
| `max_episodes_per_run` | 5,000 | 5,000 | Baseline, proof, sibling and evaluation attempts |
| `max_seconds_per_run` | 3,600 | 3,600 | Checked before each new call/episode; transport timeout bounds an in-flight call |
| `max_calls` | 50,000 | 2,000,000 | Persistent lifetime reservations; never resets |
| `max_episodes` | 10,000 | 120,000 | Persistent lifetime attempts; never resets |
| `step_budget` | 16 | 16 | Native action allowance plus terminal report |
| `max_tokens_per_call` | 1,024 | 1,024 | Same cap for all roles |
| Learning calls / failure | B ≤ 2; C = 1 | Same | Independent RCA/check for B; own reflection for C |
| Diagnostic episodes / failure | ≤ 3 per arm | Same | Failed-case replay plus both sibling sides |

For one subject seed and all 763 pairs, without INFRA/retries: baseline = `4 × 763 × 2 = 6,104` episodes; test A/B/C = `763 × 2 × 3 = 4,578`; at most 6,104 baseline failures each allow six diagnostic episodes across B/C, giving a ceiling of **47,306 episodes**. At 17 subject calls per episode plus three learning calls per failure, the conservative call ceiling is **822,514**. Actual usage depends on failures/rejections and early termination; no budget is padded. The larger lifetime proposal allows retries, while per-run caps limit each session. Multiply ceilings by the subject-seed count. Lifetime caps stop further progress; increasing them requires a separately reviewed new run rather than resetting accounting.

On any INFRA stop, the process writes `resume.json` and a report from fully completed folds only. Exit code 3 means a clean stop, including caps. An incomplete A/B test fold stays pending and contributes no behavioral denominator. If A/B are complete and C is interrupted, that primary fold remains reportable; C is separately labelled pending/unavailable and cannot withhold primary results. Rerun the identical command for transport/empty-content/interruption stops or per-run caps. Completed episodes and terminal learning outcomes are reused; INFRA tasks are requeued. Reservations made before a crash still count. Partial journal tails are recovered; complete corrupt records fail closed.

For `USAGE_LIMIT` or `AUTH_ERROR`, recover the underlying account/transport first, then use the same command with the explicit resume flag:

```bash
python3 -B -m runner.cli folds --config configs/cv_mock_partial.json --out artifacts/cv_partial_review --resume-usage-limit
```

The offline fixture never contacts an account; tests inject these failures. The flag clears a recorded pause and does not reset lifetime usage. Each invocation has one nonblocking session lock. Fold journals/libraries live under `fold_0` … `fold_4`, but every fold shares the same persistent `budget.json` counters. Run bindings include hashes of the runner/learning protocol sources, config, manifest and selected cohort; resume rejects changes. Each fold has its own subject instance, training baseline, learning journal and frozen B/C libraries. Diagnostics and sibling selection are restricted to that fold's training families. A has no lessons. Test episodes start fresh after freeze; test traces never enter that fold's learner.

`report.json` and aggregate `A.jsonl`, `B.jsonl`, `C.jsonl`, `decisions_A.jsonl`, `decisions_B.jsonl` contain only the completed-fold prefix. The report includes planned/reported pairs, completed/pending folds, fixture/subset status, stops, INFRA attempts and resource usage. `pooled_held_out` weights pair-seed observations equally; `equal_family_weighted` averages within family then across families equally. Both include per-arm rates and two-sided 95% percentile family-cluster CIs for paired accuracy, needless hold and false done. Primary B−A and secondary B−C have paired cluster CIs; all observations/seeds from a sampled family move together across arms. C has its own disclosed B/C alignment and cannot change primary bars.

Primary bars remain: pooled paired gain B−A ≥ .08; its lower CI endpoint > 0; B needless hold increase ≤ .03; B false done ≤ A; all 763 pair-seeds complete in A/B across five folds. Partial results can be descriptive but never meet full coverage. Mock bar calculations are plumbing checks and are never evidence about model behavior.

The fixed seed is **20261217** for GroupKFold equal-size ties. Groups are placed in decreasing size into the least-loaded fold, with fold-id tie breaking. Bootstrap seed is **20261216**; subject seed is **17**. Test folds contain **369/200/65/65/64 pairs** and **1/1/11/11/11 families**. Intact giant families force imbalance. Single-family bootstrap CIs are degenerate, and prefix results do not represent all families. Bootstrap uncertainty conditions on learned libraries and does not capture dependence from overlapping training cohorts; no power or model-effect claim is made.

Verify without registration or network:

```bash
python3 -B -m unittest discover -s tests -v
python3 -B -m runner.cli mock-e2e --out artifacts/legacy_review
python3 -B -m runner.cli cv-mock-e2e --config configs/cv_mock.json --out artifacts/cv_review
python3 -B scripts/approval_request.py --config configs/cv_live.json --out approval_request_cv_live.json
```

The last command writes only an **unsigned** request bound to the plan, exact CV config file and CV manifest. Do not create `owner_authorization.json`, register, push or run a live model as part of this build verification.
