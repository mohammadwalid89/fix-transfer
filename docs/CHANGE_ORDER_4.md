# Change order 4 — enable the final live CV run (small, final)

Owner: Mohammad. He decided on Dec 17, 2026 12:59 PKT to close FT-1 after ONE final live run of the Change order 3 design. Live runs were approved Dec 16 15:28 PKT (overnight only) and Dec 17 12:59 PKT. The lead records these approvals; you do not sign anything.

This is the last change order. Keep it small. Do not redesign, redraw folds, change cases, bars, scorer, seeds or caps semantics.

## Do

1. Allow the `folds` command to use live transports, gated exactly like the old live path: `authorize()` must require `allow_live: true` in the config AND an `owner_authorization.json` whose recorded SHA-256 of the config file and `plan_ft1.json` match the files on disk. Without both, live must still be refused before adapter construction (keep that test; add one for the authorized path using doubles).
2. CV has no holdout to unlock: the authorized live `folds` path must not require a rengine run or holdout unlock. State this in RUNBOOK and REPORT_A as a disclosed deviation: the engine's sealed-holdout lifecycle does not fit grouped CV; integrity rests on fold isolation (lessons only from other folds), fixed fold order, append-only journals and the unchanged strict scorer.
3. Add `configs/cv_live.json`: subject = Haiku via the existing Claude subscription CLI adapter (`claude` CLI, model `claude-haiku-5-5`); RCA and checker = the existing different-provider adapters as Stage B already configures them (copy model ids and caps from `configs/stage_b.json`). `max_folds: 5`; folds run in fixed order and stop cleanly at the first of: all folds done, any hard cap, auth/usage-limit INFRA stop, or a wall-clock deadline field `stop_at_utc` (set it to `2026-12-18T07:15:00Z`). A stop mid-fold must leave completed folds' results valid and the report labelled PARTIAL with folds/pairs covered.
4. Make `scripts/approval_request.py` (or a sibling) able to emit the unsigned request for `cv_live.json` so the lead can copy it to `owner_authorization.json`.
5. RUNBOOK: one command for the live run and one for resume.
6. Full suite must pass with no test weakened or removed; run it and the CV mock e2e. Append a short "Change order 4" section to REPORT_A.md.

## Do not

Run any live model, create `owner_authorization.json`, push, touch network, edit `cases/`, the strict scorer or its pinned hashes.
