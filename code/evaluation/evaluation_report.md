# Evaluation Report — Ghost Data Still Exists

All numbers come from the scripts in this folder:

```bash
python3 code/evaluation/main.py          # 32 labelled samples: metrics + per-case diffs
python3 code/evaluation/custom_cases.py  # 8 custom trap cases built by us
python3 -m audit.validate ../output.csv  # (from code/) contract checks on the 518-row submission
```

## Metric definitions

| Metric | Definition |
|---|---|
| Case-level status accuracy | `deletion_status` exactly equal to gold |
| Step precision / recall / F1 | steps matched as a multiset on `(phase, system_id, resource_id, operation, state)` |
| Evidence accuracy | `evidence_id` equal to gold, over matched steps |
| Field-level accuracy | per field, position-aligned with the gold array (gold length as denominator) |
| Sequence accuracy | the whole `steps_json` array identical to gold (every field, same order) **and** status correct |

## Final results (32 labelled samples, rules + local OCR, no LLM)

| Metric | Score |
|---|---|
| **Case-level status accuracy** | **1.000** (32/32) |
| Step precision | 0.995 |
| Step recall | 0.974 |
| **Step F1** | **0.984** |
| **Evidence accuracy** | **1.000** |
| **Sequence accuracy (exact array)** | **0.875** (28/32) |
| Field accuracy — phase | 0.979 |
| Field accuracy — system_id | 0.959 |
| Field accuracy — resource_id | 0.953 |
| Field accuracy — operation | 0.959 |
| Field accuracy — state | 0.959 |
| Field accuracy — evidence_id | 0.979 |

Full submission (518 requests): validator reports **0 contract problems** (header, row count and
order, valid JSON, consecutive `step_no`, allowed phase/operation/state triples, canonical order,
no evidence captured after `audit_at`, empty `evidence_id` on future steps, every remediated
resource verified). Status mix: 360 INCOMPLETE, 148 COMPLETE, 10 NOT_APPLICABLE — the 10
non-deletion requests match the 10 independent `CLASSIFY_REQUEST … non-deletion` events in
`system_activity.csv`.

## How each improvement moved the samples

Each row is one change, measured with `python3 code/evaluation/main.py` immediately after it.

| # | Change (failure it fixed) | Status | Step F1 | Evidence | Sequence |
|---|---|---|---|---|---|
| 1 | Baseline: parsers for all formats → per-resource latest state at `audit_at` → policy → canonical planner | 0.906 | 0.828 | 0.993 | 0.156 |
| 2 | **Workflow-run account matching.** Most requests' accounts exist only as "Deletion worker submitted primary profile account_X" ~1 h before `reported_at`; match with time window + evidence ownership + reported_status↔run result + one-to-one propagation. Also: `subject_ref` lookup keys; retained audit records seen in later captures still verified on INCOMPLETE cases; invented legal-hold ids removed | 0.906 | 0.930 | 0.971 | 0.438 |
| 3 | **Unsupervised phase attribution.** Anonymized analytics records carry no identifiers; their "Policy action completed" activity sits at a constant sub-minute phase after its own run's account submission. Phase learned as the mode of residues over all feasible (action, run) pairs | 0.906 | 0.941 | 0.972 | 0.562 |
| 4 | `connector_heartbeat` lines carry `enabled=true` (was filtered as noise); a request's account is the one its own run processed (repeat requesters); closest-phase match | 0.938 | 0.955 | 0.983 | 0.656 |
| 5 | Snapshot-scope absence: a resource missing from a full capture of its system is evidence of absence (cited for COMPLETE) | 0.938 | 0.955 | 0.983 | 0.719 |
| 6 | Content-based categories: support-platform PDF = `SUPPORT_ATTACHMENT` (DELETE), contact-index copies = `SECONDARY_IDENTIFIER` (DELETE); tombstone proves account deletion | 1.000 | 0.976 | 0.995 | 0.781 |
| 7 | Tie-breaking ambiguous runs by phase agreement of the subject's own evidence-linked actions, strictly one-to-one (fixed a bug giving two requests the same run) | 1.000 | 0.984 | 1.000 | 0.875 |
| 8 | **Local OCR for screenshots** (8 test cases had *no* steps without it) — first version regressed samples to 0.812 by attaching old screenshots to newer requests | 1.000 | 0.974 | 1.000 | 0.812 |
| 9 | **Episode scoping:** a person can file several requests; evidence up to an earlier request's `audit_at` belongs to that request | 1.000 | 0.984 | 1.000 | 0.875 |

## Custom evaluation cases (created by us)

`custom_cases.py` builds a self-contained synthetic dataset per case in a temp directory, runs the
real engine, and compares status and every `(operation, resource_id, evidence_id)` step.

| Case | Trap it isolates | Expected | Result |
|---|---|---|---|
| `clean_complete` | Everything already treated: COMPLETE must cite evidence for each check | COMPLETE, 2 cited checks | PASS |
| `later_evidence_trap` | A remaining search entry visible only in evidence captured **after** `audit_at` | COMPLETE (later evidence ignored) | PASS |
| `historical_email_hash` | Analytics record carries only sha256 of an email the user changed away from | INCOMPLETE: EXPOSED_PII → ANONYMIZE | PASS |
| `lookalike_decoy` | `test.person.jr@` search entry must not be attributed to `test.person@` | COMPLETE | PASS |
| `heartbeat_active_flow` | Connector state only on a heartbeat line, joined to the lookup key by trace id | INCOMPLETE: ACTIVE_DATA_FLOW → DISABLE first | PASS |
| `restore_before_delete` | Restorable backup + remaining export | BLOCK_RESTORE ordered before DELETE | PASS |
| `tombstone_with_pii` | Deleted-account tombstone still shows the email | REDACT (keep reference), not DELETE | PASS |
| `non_deletion_other_language` | Spanish "change my phone, I don't want to close the account" | NOT_APPLICABLE, `[]` | PASS (after fix) |

**Result: 8/8.** The last case initially **failed** — negations were only recognised in English —
which led to multilingual negative patterns (es/pt/fr/de/ja/ko). Re-checking all 550 real request
texts afterwards showed no change in their classification (10 non-deletion, no new false negatives).

## Remaining sample failures (4/32) and why we did not "fix" them

| Case | Difference | Cause |
|---|---|---|
| case_04 | missing `account_004`, `analytics_901` | Only link is the naming convention `account_004 ↔ user_04`; no participant-visible evidence ties them. Encoding the convention would be overfitting. |
| case_18, case_20 | missing one retained `audit_record` each | The record id appears in **no** participant file (evidence ceiling). |
| case_23 | `account_7015` instead of `account_410` | Two runs with identical result (FAILED) in the same window and no evidence-linked actions to fingerprint: a genuine tie, broken deterministically. |

Ceiling given the data: 29–30/32 exact. 112 test requests are flagged `ambiguous_workflow_account`
(resolved by fingerprint or deterministic tie-break) and 10 `no_account_observation`
(hand-made screenshot families whose account is not in the data).

## Failures found during development and improvements made

1. **Account links invisible in evidence** → workflow-run reconstruction (row 2).
2. **Anonymized records unlinkable by design** → label-free phase estimation (row 3).
3. **Log noise filter removed real state** (`connector_heartbeat`) → noise list narrowed (row 4).
4. **Decoys** (`g.silva76.jr@…`, look-alike search hits) → exact normalized matching only; a record whose own identifiers name someone else is never linked via a matching lookup key.
5. **Invented identifiers** (legal-hold ids built from order numbers) → removed; only catalogued ids become resources.
6. **Alias collisions** (`user_17` matched inside a legal register) → aliases must be distinctive names, word-bounded.
7. **OCR artefacts** (`audit_record_oo3`, `1data_flow_9846`, emails glued to ids with `·`/`-`) → OCR-tolerant id regex and token cleaning before identifier extraction.
8. **Repeat requesters** (three people filed two requests each) → episode scoping (row 9).
9. **English-only intent negations** → multilingual patterns (custom case 8).
