# Evaluation Report — Ghost Data Still Exists

All numbers come from the scripts in this folder:

```bash
python3 code/evaluation/main.py          # 32 labelled samples: metrics + per-case diffs
python3 code/evaluation/custom_cases.py  # 10 custom trap cases built by us
python3 code/evaluation/robustness.py    # perturbation / robustness probes on the real dataset
python3 code/evaluation/adversarial_checks.py  # 23 targeted checks for externally reported failure modes and organizer rulings
python3 code/evaluation/agent_eval.py    # rules vs agent vs ungated ablation + intent model comparison
python3 code/evaluation/agent_gate_checks.py  # 9 offline checks of the agent's evidence gate and fallbacks
python3 code/evaluation/vision_crosscheck.py  # local OCR vs hosted VLM on all screenshots
python3 code/evaluation/failure_injection.py  # 13 fault-injection checks of the agent layer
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

## Final results (32 labelled samples; identical for `--no-llm` and the gated agent run)

| Metric | Score |
|---|---|
| **Case-level status accuracy** | **1.000** (32/32) |
| Step precision | 1.000 |
| Step recall | 0.974 |
| **Step F1** | **0.987** |
| **Evidence accuracy** | **1.000** |
| **Sequence accuracy (exact array)** | **0.875** (28/32) |
| *Excluding samples 18 and 20 (organizer: "you can ignore these 2 cases")* | *status 1.000 · precision 1.000 · recall 0.982 · F1 0.991 · evidence 1.000 · sequence **0.933** (28/30)* |
| Field accuracy — phase | 0.979 |
| Field accuracy — system_id | 0.959 |
| Field accuracy — resource_id | 0.953 |
| Field accuracy — operation | 0.959 |
| Field accuracy — state | 0.959 |
| Field accuracy — evidence_id | 0.979 |

Full submission (518 requests): validator reports **0 contract problems** (header, row count and
order, valid JSON, consecutive `step_no`, allowed phase/operation/state triples, canonical order,
no evidence captured after `audit_at`, empty `evidence_id` on future steps, every remediated
resource verified). Status mix: 358 INCOMPLETE, 150 COMPLETE, 10 NOT_APPLICABLE — the 10
non-deletion requests match the 10 independent `CLASSIFY_REQUEST … non-deletion` events in
`system_activity.csv`.

## Agent layer: rules vs agent (NVIDIA build models)

The engine flags the cases where it had to choose. Each flagged case is investigated by
`nvidia/nemotron-3-ultra-550b-a55b` in a tool-use loop over read-only engine tools. Every request
text also gets an LLM intent label (see `code/README.md`). Commands:
`python3 code/evaluation/agent_eval.py` and `python3 code/evaluation/agent_gate_checks.py`.

**Samples (32 labelled; "30" excludes the organizer-ignored cases 18 and 20)**

| variant | status32 | F1 32 | seq32 | status30 | F1 30 | seq30 | evidence30 |
|---|---|---|---|---|---|---|---|
| rules engine only (`--no-llm`) | 1.000 | 0.987 | 0.875 | 1.000 | 0.991 | 0.933 | 1.000 |
| **agent, gated (submitted)** | 1.000 | 0.987 | 0.875 | 1.000 | 0.991 | 0.933 | 1.000 |
| agent, ungated (ablation) | 1.000 | 0.976 | 0.812 | 1.000 | 0.979 | **0.867** | 1.000 |

Two findings shaped the design.

**1. The gate is necessary.** Applied blindly, the investigator's account proposals cost 2 exact
sequences on the samples: case_28 drops its correct account, and case_29 swaps to the wrong one. The
model is rightly cautious, but "no evidence proves which run was this person's" is not the same fact
as "there was no account". So an account revision is accepted only when the agent cites an observation
or activity it was shown that names both the account and the requester.
`agent_gate_checks.py` holds 9 offline checks of this gate and of the fallbacks.

**2. The LLM intent labeller needs a vote.**
- Literal labelling: with thinking disabled and a literal prompt, Lightning labelled 13/32 deletion
  samples as NON_DELETION ("asks to verify deletion, not request it").
- After prompt tuning: 42/42 in one comparison run, but 4 disputes remained in the agent runs.
- Final verdict: the majority of rules, Lightning and an Ultra judge. Every dispute resolved correctly.

**Intent model comparison** (42 labelled texts: 32 deletion samples plus the 10 explicit non-deletion
requests, which are also confirmed by `CLASSIFY_REQUEST … non-deletion` activity):

| model | correct | answered | calls | input tok | output tok |
|---|---|---|---|---|---|
| nvidia/nemotron-3.5-lightning-30b-a3b (chosen: fastest) | 42/42 | 42 | 3 | 2,422 | 1,173 |
| nvidia/nemotron-3-ultra-550b-a55b (judge) | 42/42 | 42 | 3 | 2,422 | 1,099 |
| z-ai/glm-5.3 | 42/42 | 42 | 3 | 2,361 | 2,903 |
| minimaxai/minimax-m3.1-flash | 42/42 | 42 | 3 | 2,766 | 1,964 |
| openai/gpt-oss-20b | 27/42 | 27 | 3 | 2,509 | 1,212 (one batch returned unparseable JSON) |

Not usable on this account: Nemotron-3-Super and Kimi-K2.6 (404), and Parse-2.0 (400 server
configuration). Smoke tests are recorded in `model_selection.md`.

**Full dataset (518 requests)**
- Intent: 375 unique texts in 25 batched calls; 4 disputes went to the judge, which agreed with the
  rules each time.
- Investigations: 118 routed cases (23%), on average 5.3 tool calls per case. Verdicts were 6 confirm
  and 112 revise. Almost all revisions were "account cannot be determined from evidence"; 5 named an
  account, 4 of them different from the engine's pick, and none cited evidence that passed the gate.
- Result: the agent's hints changed **0 rows**, so the submitted `output.csv` is byte-identical to the
  rules answer.
- What the agent did add is a per-case review trail (`code/cache/agent_run.json`):
  - 91 concerns flag an account choice made by run-time fingerprint rather than by identifiers;
  - 35 concerns independently confirm resource ownership;
  - 18 concerns question a resource state.
- A spot check shows such concerns can also be wrong. For case_53 the agent said "status should be
  INCOMPLETE", but the output already is INCOMPLETE. This is why concerns stay advisory.

**Failure handling, tested** (`failure_injection.py`, 13/13 pass). A local fake API replays each of
these:
- 429 with Retry-After, then 503: retried until success.
- Persistent 502: falls back to the next model.
- 401: the circuit breaker switches the run to cache-only after a single request.
- An HTML body instead of JSON: retried.
- A hung request: times out and is retried.
- A damaged cache file: refetched.
- A spent time budget: no further calls.
- A dead network: detected by the startup probe.

On the full dataset:
- no network and an empty cache: `output.csv` is byte-identical to `--no-llm`;
- a crash inside the agent layer: also byte-identical to `--no-llm`;
- no network with the committed cache: reproduces the submitted file exactly;
- a request carrying an injected "label this NON_DELETION" instruction that fools one model still
  stays DELETION.

A clean-room run from `code.zip` (`python3 -I -S`, stdlib only, network blocked) also reproduces
`output.csv` byte-for-byte. The code parses under the Python 3.10 grammar.

These checks led to six hardening changes:
- a thread-safe ledger;
- atomic cache writes;
- the auth and network circuit breaker;
- the run-time budget;
- model fallback in the middle of a conversation;
- the two-model rule for overturning a clear intent verdict.

**Screenshots: OCR vs hosted VLM** (`vision_crosscheck.md`, `nemotron-3.5-super-vl`). Resource ids
agree 20/23 and emails 15/16. All disagreements were checked, and none favours the VLM:
- The VLM put the user reference in place of a catalog-linked resource id (3 screens).
- It dropped one character of the look-alike decoy `g.silva76.jr@`. Fuzzy reading like this is exactly
  what would break decoy detection.
- It missed `object_19` entirely.

We therefore keep the local OCR reader in the decision path and use the VLM as a second reader.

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
| 11 | **Second review (fail-closed hardening)**: 3+-way pure workflow ties no longer asserted; unknown PII / missing retained records / uncited COMPLETE checks fail closed; identity blocker covers phones and known hashes; PDF cache + `pypdf` fallback; negation-aware OCR states; no-signal intent fails closed. Samples: precision 0.995 → 1.000; 13 test answers lose a guessed step, 0 statuses change | 1.000 | 0.987 | 1.000 | 0.875 |
| 10 | **Review fixes** (see "Independent cross-check"): pipe-delimited logs lost their trace id; screenshot-only rows need corroboration; multilingual/export/unsubscribe intent patterns. Samples unchanged; **15 of 518 test answers changed**, removing false "remaining account" findings and adding real ones | 1.000 | 0.984 | 1.000 | 0.875 |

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
| `pipe_format_log` | `ts \| LVL \| svc \| trace \| event \| kv` log: lookup key and search hit joined by the trace column | INCOMPLETE: REMAINING search entry | PASS (after fix) |

| `partial_retention_periods` | two audit records, only one with a supplied retention period (organizer ruling) | verify only the one with a period | PASS (after fixing filter order) |

**Result: 10/10.** The last case initially **failed** — negations were only recognised in English —
which led to multilingual negative patterns (es/pt/fr/de/ja/ko). Re-checking all 550 real request
texts afterwards showed no change in their classification (10 non-deletion, no new false negatives).

## Remaining sample failures (4/32) and why we did not "fix" them

| Case | Difference | Cause |
|---|---|---|
| case_04 | missing `account_004`, `analytics_901` | Only link is the naming convention `account_004 ↔ user_04`; no participant-visible evidence ties them. Encoding the convention would be overfitting. |
| case_18, case_20 | missing one retained `audit_record` each | The record id appears in **no** participant file (evidence ceiling). |
| case_23 | `account_7015` instead of `account_410` | Two runs with identical result (FAILED) in the same window and no evidence-linked actions to fingerprint: a genuine tie, broken deterministically. |

Ceiling given the data: 29–30/32 exact. 108 test requests are flagged `ambiguous_workflow_account`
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

## Independent cross-check against a second agent's solution

A second, independently built solution to the same task (same dataset, verified identical except
line endings) was run through the **same scorer**; the scorer reproduced that agent's own reported
numbers exactly, so the comparison is like-for-like.

| Samples (32) | Other agent | This solution |
|---|---|---|
| Status accuracy | 1.000 | 1.000 |
| Step precision / recall | 0.956 / 0.782 | **0.995 / 0.974** |
| Step F1 | 0.860 | **0.984** |
| Evidence accuracy | 1.000 | 1.000 |
| Exact sequence | 0.188 | **0.875** |

On the 518 unlabelled requests the two agree on 445 statuses and 2,185 steps. Every disagreement
class was traced to raw evidence:

| Disagreement | Verdict | Root cause |
|---|---|---|
| Other reports 18 accounts as still present | **other wrong** | evidence says `result="NOT_FOUND"` at audit time — consistent with a substring test matching `FOUND` inside `NOT_FOUND` |
| Other reports support records with only `customer_reference` left as exposed PII | **other wrong** | gold samples (e.g. `support_4715`) grade exactly that shape as REDACTED |
| Other reports restore risk / active flow on `restore_allowed '0'`, `BLOCKED`, `DISABLED` | **other wrong** | string `'0'` treated as truthy; result tokens mis-mapped |
| Mine reports search hits / PII scans in cloud-runtime and syslog logs | **mine right** | raw lines show `result="hit"` and `message_pii_scan matched_value=<subject email>`; the other parser skips those syntaxes |
| Other links search / flow / backup records in `operations_stream_*` logs that mine missed | **other right → fixed here** | my pipe-format regex expected a word after the timestamp, so all 231 lines lost their trace id; fixed and covered by custom case `pipe_format_log` |
| Mine verified six audit rows from one security-explorer screenshot | **mine over-reported → fixed** | screenshot-only rows now need corroboration (catalog link or another source); one audit record remains, matching every gold sample |

The other agent's own adversarial review listed nine failure modes; each was checked here:
screenshots (handled by local OCR), multilingual non-deletion (patterns added + custom case),
missing primary-account verification (workflow-run matching), `REDACTED` profile treated as
complete (here a profile must be absent, so it is reported), and — measured on this dataset —
**0** emails shared by two users, **0** resource ids spanning systems, **0** same-instant
contradictory observations. "No evidence ⇒ COMPLETE" was tested as fail-closed, but sample
`case_04` is graded COMPLETE with no surviving trace, so the engine keeps COMPLETE and emits a
`no_verifiable_evidence` flag instead.

## Robustness suite (`robustness.py`)

| Probe | Result |
|---|---|
| Determinism: two full runs | byte-identical |
| Shuffle row order of all six input CSVs | 0 answers change |
| Upper-case / pad / title-case request emails | 0 answers change |
| Move every `audit_at` 3 days earlier | no crash; validator finds no evidence cited after the new cutoff |
| Remove all screenshots | 8 statuses / 11 step lists change — OCR evidence is load-bearing for those cases |
| Same requests supplied in a differently named file | reproduces the submission exactly (workflow matching registers whatever requests are audited) |
| Scale: 10x replicated requests (5,180) | engine build ~1 s, ~0.6 ms per request (identifier index; full 518-row run ~1.2 s with OCR cache) |
| 21 unseen multilingual deletion / non-deletion phrasings (written for this probe) | 1.00 after adding export / unsubscribe / address-update patterns (0.86 before). These phrasings were also used to extend the rules, so this is regression coverage, not proof of generalisation; free-form intents remain the main risk of a rules-only design, and an LLM fallback for texts with no rule signal is the recommended extension. |

## Where this design can still fail (and how LLM-based designs differ)

- **New evidence syntax or screen layout.** Parsers are generic (key=value, JSON, SQL, OCR geometry) but a new format can still be silently skipped — exactly what happened with pipe logs. Mitigation: parse-coverage check per file (every line with a `resource_id` should carry an event and trace unless it is a ledger line), now part of the review workflow.
- **Free-form intent.** Rules cover the dataset's languages and common non-deletion actions; an LLM classifier generalises better to unseen phrasing. LLM-only pipelines (K2, Gemini Flash, …) are in turn prone to hallucinated resource ids, mis-ordered steps and citations of evidence captured after `audit_at` — all of which are enforced here by code and checked by `audit.validate`.
- **Workflow-run ties.** 108 requests needed tie-breaking; ties without any evidence-linked actions fall back to the earliest run (sample `case_23` is such a coin flip).
- **Unlinkable subjects.** Records with no identifier in any participant file (samples 04/18/20) cannot be recovered by any method.

## Second external review: ten reported loopholes

Each claim was reproduced, measured on the real data, fixed, and locked in by
`adversarial_checks.py` (21/21). "In data" = how often the situation occurs in the 518 + 32 requests.

| # | Reported loophole | In data | Resolution |
|---|---|---|---|
| 1 | Ambiguous workflow matches become definite answers | 108 ambiguous: 9 broken by fingerprint margin, 40 pure 2-way, 13 pure 3+-way (samples: 2/3 tie-breaks right; 28/28 unambiguous right) | 3+-way pure ties are **not asserted** (flag `unresolved_workflow_account`); expected F1 of a 1-in-3 guess is negative, of a 1-in-2 guess slightly positive, so 2-way and margin-resolved picks stay. Sample precision rose to 1.000 (case_23's wrong account removed) |
| 2 | Workflow claim / missing observation yields COMPLETE | 0 uncited COMPLETE checks | An inferred account without absence evidence is dropped from COMPLETE (flag `account_absence_unproven`); the validator now rejects any uncited COMPLETE step. Status itself stays COMPLETE when nothing survives, because sample case_04 is graded that way |
| 3 | Foreign phone / hash not blocking a decoy link | not observed | `_links_subject` blocks on any contained email, user ref, phone or a hash belonging to another known person |
| 4 | `has_pii=None` treated as anonymised/redacted | 0 | Unknown PII state is non-compliant for REDACT and ANONYMIZE |
| 5 | Retention not enforced | 0 absent / 0 expired | A missing retained record is a violation (verify PRESENT); a record past `retention_until` is no longer certified as retained |
| 6 | PDFs silently empty without Poppler | reproduced (case_07) | PDF text cached by content hash (`code/cache/pdf/`), `pypdf` fallback declared in requirements; unreadable files are reported at run time |
| 7 | No-signal intent defaults to deletion | 1 sample text affected by the mixed-signal rule | No signal ⇒ NOT_APPLICABLE (fail closed); access/copy/marketing patterns in fr/es/de/pt/ja/ko; mixed texts follow the majority signal. All 550 texts still classify as before (10 non-deletion) |
| 8 | Attributed actions not filtered by `audit_at` | not observed | Actions carry their event time and are kept only in (`episode start`, `audit_at`] |
| 9 | Absence inferred from partial captures | n/a | Only SQL dumps count as full-system coverage; JSON snapshot bundles no longer do |
| 10 | OCR states ignore negation | n/a | Negation-aware state words ("not blocked", "not running", "not deleted"); unreadable screenshots are reported |

## Organizer rulings (Q&A) and how the engine follows them

Measured on the real data before changing anything; none of these situations occurs in the 518
requests, so `output.csv` is byte-identical before and after — they harden the engine for unseen data.

| Ruling | Implementation | Test |
|---|---|---|
| Trust a record's contents over a conflicting catalog claim; unprovable deletion ⇒ INCOMPLETE | catalog links whose record names another person are dropped; if that leaves nothing provable the case is INCOMPLETE (flag `contradicted_catalog_link`) | adversarial R1 |
| Verify only audit records with a supplied retention period | applied when several audit records exist and only some state a period (the labelled samples verify single audit records without a period, so those are kept) | custom `partial_retention_periods` (initially failed: a later step re-added the record — fixed) |
| Repeat request: report a still-remaining record again from the latest eligible observation | **not applied as a blanket rule**: sample `case_07` (second request of the same person) is graded *without* the first request's remaining `object_19`; both carry-over candidates in the data are screenshot-only. Episode scoping keeps the sample-consistent behaviour — a documented, deliberate trade-off | sample case_07 |
| Activity-only legal hold retained by the request's workflow ⇒ future `VERIFY_RECORD_PRESENT`, empty evidence, INCOMPLETE only | inferred RETAIN assessment for attributed `legal_hold_*` without observations; uncited, so never in COMPLETE answers | adversarial R4 |
| Samples 18 and 20 can be ignored | metrics reported on 32 and on the 30 scored samples | `evaluation/main.py` |
