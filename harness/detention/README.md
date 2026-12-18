# Lesson storage and retrieval

`Learning` only accepts genuine scored dev failures. The original subject trace is preserved for RCA/checking; rejected, unproven, INFRA and singleton-sibling outcomes are explicit in `learning.jsonl`. `lessons_B.json` contains only accepted/proven policies. `lessons_C.json` contains the subject's reflections, regardless of diagnostic success. No learner opens holdout case content.

A library item has a short `trigger` and `policy`, origin task, dev provenance, family/category and SHA-256 dedupe id. The id hashes whitespace-normalized lowercased trigger+policy. Exact normalized duplicates are merged (first provenance retained); this is not semantic deduplication.

Retrieval tokenizes category/trigger/policy words (splitting underscores and dots), assigns 4 points to category matches, 3 to family matches, and 1 per shared keyword, sorts by descending score then lesson digest, and takes at most three. Policies with no metadata match remain globally eligible, ordered by digest, so unseen template families can receive general lessons. Their explicit trigger determines applicability. Metadata-only retrieval never uses expected answers or holdout observations to update the library. No embeddings, network or LLM retrieval is used.

Policies reject case ids, numeric literals, URLs/email addresses and missing/long triggers. This syntactic filter cannot prove that a general-looking lesson contains no answer; B's independent checker must assess that semantic property. C deliberately has no independent semantic check. The failure context stays in the learning audit log, never in the retrieved policy text.

`frozen.json` binds both library files, split, config, seeds and learning log. Evaluation verifies these bindings; the CLI rejects further live learning after freeze. Local hashes prevent accidental drift, not malicious edits by a file owner.
