# FT-1 change order 3 — final design, wrap-up run (owner Dec 17 12:59 PKT: get this to a good end and close)
No live data exists. Replace the single dev/holdout split with standard grouped cross-validation:
1. 5-fold GroupKFold by template family over all 763 pairs (deterministic, fixed seed recorded; each family in exactly one test fold). For each fold: build lessons (B: Detention with independent RCA check; C: own reflection) ONLY from failures on the other 4 folds' families, then evaluate A/B/C on the test fold. Lessons never see test-fold families.
2. Report both pooled held-out results (all pairs) and equal-family-weighted results, per arm, with family-cluster bootstrap CIs; primary contrast B vs A (bars unchanged), C secondary.
3. Budget-aware: config `max_folds` and per-run caps so a partial run (e.g. 2–3 folds) still produces a valid, clearly labelled result. Fold order fixed in advance.
4. Fix the current failing tests (KeyError 'provenance' and any others) without weakening any test or the scorer. Full suite + mock-e2e must pass. Update RUNBOOK (one command to run folds in order with caps and INFRA resume), REPORT_A ("Change order 3"), STATUS, unsigned approval_request.json.
No live models, network, registration, push, owner_authorization.json.
