# FT-1 change order 2 (lead, before any live data; within the owner's Dec 16 15:28 PKT approval of a ~250-pair holdout redraw)
Problem: change order 1 met the pair count but gives only 5 holdout families, one with 200 pairs. A family-cluster bootstrap over 5 clusters cannot support the primary claim, which defeats the purpose of the redraw. No model has been run; no outcome data exists.
Redraw with these constraints, otherwise same rules as change order 1:
- holdout 200–300 pairs (target 250); at least 10 holdout families; no single holdout family > 25% of holdout pairs; every source domain that has ≥3 families keeps at least 1 family in dev.
- Deterministic from a NEW salt (keep v1 and v2 salts as split_salt_v1.txt / split_salt_v2.txt, mode 0600); salted family order + a deterministic search that satisfies the constraints and minimizes |count−250|. No category/outcome-based hand picking.
- If no subset satisfies all constraints, choose the deterministic subset minimizing constraint violation in this priority (≥10 families, ≤25% max share, count band) and state exactly which constraint failed.
- Update split.json, snapshots, approval_request.json hashes (unsigned), RUNBOOK/arms/REPORT_A ("Change order 2"), STATUS; rerun full suite + mock-e2e into artifacts/mock_change_order_2. No live models, network, registration or push. Do NOT create owner_authorization.json.
