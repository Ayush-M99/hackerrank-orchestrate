# Plan — Ghost Data Still Exists: Deletion-Audit Agent

## Context

HackerRank Orchestrate (Oct 2026). Repo unzipped at
`/home/user/repo_src/hackerrank-orchestrate-october26-main` (starter `code/main.py` and
`code/evaluation/main.py` are **empty** — greenfield). For each of 518 requests in
`dataset/deletion_requests.csv` we must output `case_id,deletion_status,steps_json` to root
`output.csv`, plus `code/evaluation/evaluation_report.md`, `code/evaluation/usage_report.md`,
README, and keep `log.txt` (AGENTS.md format, tool=Claude Code, model=claude-opus-5-5) updated every turn.

Chosen strategy: **deterministic evidence engine + surgical LLM/VLM**, evaluation-first,
confidence-routed LLM repair that returns *facts, never steps*.

**Provider (user decision): Anthropic Claude** via the `anthropic` SDK, key from `ANTHROPIC_API_KEY`
env var only (never logged/committed). `claude-haiku-5-5` for intent classification,
`claude-sonnet-5-5` for screenshot/PDF extraction and the repair pass. Temperature 0, structured JSON
output, prompt caching, disk cache of every answer. `--no-llm` keeps the pipeline runnable without a
key (keyword intent + pdftotext; screenshots skipped with a confidence flag). Load the `claude-api`
skill before writing `llm.py` to confirm current model IDs, params and pricing for usage_report.md.

## What the data told us (ground truth for the design)

**Output rules reverse-engineered from all 32 samples**
- Phases: FINDING → REMEDIATION → VERIFICATION. Within a phase: operation order of the spec table,
  then `system_id`, then `resource_id` (string sort). Remediation therefore always does
  DISABLE_DATA_FLOW → BLOCK_RESTORE → DELETE → REDACT → ANONYMIZE.
- VERIFICATION lists the **final required state of every relevant resource** of the subject — not just
  remediated ones: account ABSENT, retained `security_service` audit record PRESENT, tombstone
  REDACTED, analytics ANONYMIZED, flows DISABLED, backups BLOCKED (cases 06, 11, 26).
- COMPLETE ⇒ verification only, each citing the evidence proving that resource's state (can differ per
  resource: case_04 cites evidence_54 and evidence_56). INCOMPLETE ⇒ findings cite evidence;
  remediation + verification use `""`. NOT_APPLICABLE ⇒ `[]`.
- Finding mapping: should-be-gone & present → REPORT_REMAINING_RECORD; must-redact/anonymize & PII
  present → REPORT_EXPOSED_PII; enabled connector → REPORT_ACTIVE_DATA_FLOW; `restore_allowed` backup
  → REPORT_RESTORE_RISK.
- Category comes from **content**, not system: case_12 `analytics_9914` is a contact record with
  `email_opt_in` keyed by the *old* email's hash → treated as DELETE, not ANONYMIZE. case_13
  `support_4218` is SUPPORT_ATTACHMENT → DELETE; case_19 `support_9553` SUPPORT_MESSAGE → REDACT.

**Dataset shape**
- Test cases span audit_at from **Jan → Oct 2026**; periodic global snapshots (evidence_62–94:
  `service_resource_export_*.json`, `customer_data_inventory_*.sql`, `resource_lookup_trace_*.log`,
  monthly cadence) exist precisely so state can be reconstructed at each audit_at.
- `case_533–542` are explicit non-deletion requests (phone fix, export, opt-out, access, "not asking
  for deletion"); `system_activity` has exactly 10 `CLASSIFY_REQUEST … non-deletion` events — a
  corroborating signal. Remaining texts are templated deletion requests in ~8 languages.
- Evidence formats: JSON exports (nested `service_exports.<system>.<collection>[]`), key=value logs
  where **lookup_key and resource_id live on different lines joined by `trace_id`**, SQLite dumps
  with `snapshot_scope(origin_system, captured_at)` per system, a pipe-delimited handover `.txt`
  (already labels category + state), 4 PDFs (pdftotext works), 11 PNG console screenshots (need VLM;
  tesseract not installed).
- Identity linking keys: email (case-insensitive — `CHOI.JIHOON94@GMAIL.COM`), historical emails/phones
  /hashes from `user_audit_log.csv`, `email_hash` (sha256), `customer_reference`/`subject_reference =
  user_X`, `LINK_RESOURCE_IDENTITY` activity rows (bridge media objects → users, "belongs only to").
- Traps: decoy look-alikes (`g.silva76.jr@gmail.com` vs `g.silva76@gmail.com`, case_28); activity
  `reported_result` contradicted by snapshots; `SYNC_RECORD`/`RESTORE_BACKUP` recreating deleted data
  (`activity_3387: backup_9287 repopulated search_4882`); replica drift; evidence after audit_at;
  legal-hold & retention facts only in PDFs.
- Environment: Python 3.13, stdlib `sqlite3`, `pdftotext` available; `anthropic` SDK not installed.

## Architecture (`code/`)

```
code/
  main.py                    CLI: run all cases → <repo>/output.csv ; --cases, --inspect <email>, --no-llm
  README.md                  setup/run (also copied to repo-root README for zip)
  requirements.txt           anthropic (optional), nothing else required
  prompts/intent.md          intent-classification prompt (versioned, cached by hash)
  prompts/media_extract.md   VLM extraction prompt → strict JSON schema
  prompts/repair.md          fact-only adjudication prompt
  audit/
    config.py                paths (resolved from repo root), operation order, rule table loader
    model.py                 dataclasses: Identity, Observation, Activity, Case, Step
    loaders.py               all dataset CSVs
    identity.py              identity graph + as-of resolution
    evidence/
      registry.py            manifest → dispatch by extension/shape; yields Observation[]
      json_records.py        service_resource_export, snapshot bundles, analytics report, export jobs,
                             connector configs, security ledger, export manifest (generic walker)
      logs.py                key=value parser + trace_id stitching (lookup_key ↔ resource_id)
      sql.py                 exec dump in in-memory sqlite; per-table → Observation; snapshot_scope time
      text.py                handover pipe rows
      pdf.py                 pdftotext + regex (retain-until, legal hold, subject ref); LLM fallback
      media.py               PNG → VLM JSON, cached in code/cache/media/<sha>.json
    activity.py              system_activity: lineage graph (sync/restore/index sources→targets),
                             identity links, request classifications — all treated as *claims*
    intent.py                rules (multilingual keywords + negation/scope patterns) + LLM + activity
    resolver.py              per case: relevant resources + state at audit_at
    policy.py                category inference + deletion_rules.csv → required end-state + violation
    planner.py               findings/remediation/verification + canonical sort + evidence choice
    confidence.py            uncertainty flags → repair routing
    llm.py                   provider wrapper, disk cache, token/cost ledger (usage.json)
    validate.py              output contract checks
  evaluation/
    main.py                  scorer + diff + custom-case runner + report writer
    custom_cases.py          programmatic fixture overlays (Python, so judges can read them)
    evaluation_report.md     generated + hand-written failure/improvement narrative
    usage_report.md          generated from usage.json of the final full run
```

**Unified Observation** (the key abstraction — every parser emits this):
`evidence_id, captured_at, system_id, resource_id, category?, identifiers{emails, phones, hashes,
names, user_refs}, state{present|absent, has_pii, enabled, restore_allowed, anonymized, redacted,
retain_until, legal_hold}, source_detail`.

## Decision pipeline per case

1. **Intent** → if non-deletion: `NOT_APPLICABLE, []`. Rules first (explicit negations: "not asking
   for deletion", "do not close", "only marketing", "copy/export/correct/change/reset"); LLM call only
   for texts the rules can't settle, cached by text hash (texts are templated ⇒ ~tens of calls).
   Cross-check with `CLASSIFY_REQUEST` activity for the subject's account.
2. **Identity** → request email (normalized) → `user_id` via current snapshot **or** audit-log old
   values; collect all emails/phones/hashes ever held (+ sha256 of each email to catch unseen hashes).
   Unresolved/ambiguous ⇒ confidence flag.
3. **Candidate resources** → every Observation/Activity whose identifiers or user_ref match the
   identity set (exact normalized match only — never fuzzy, to dodge decoys) + lineage expansion
   (sync/restore targets of the subject's resources, `LINK_RESOURCE_IDENTITY`).
4. **State at audit_at** → per resource, latest Observation with `captured_at ≤ audit_at`
   (tie-break: direct read-back > snapshot > handover > activity claim). Activities only move state if
   no later evidence contradicts; a SYNC/RESTORE after a verified delete ⇒ resource present again.
5. **Policy** → infer category (system + collection + fields, e.g. contact/opt-in ⇒ marketing-type
   DELETE; attachment owned only by subject ⇒ DELETE; shared support conversation ⇒ REDACT;
   retained audit within retention / legal hold ⇒ RETAIN; backup ⇒ RETAIN + restore blocked;
   tombstone ⇒ REDACT keep user_id). Compare required vs observed.
6. **Recreation risk** → enabled connector touching the subject ⇒ ACTIVE_DATA_FLOW; backup with
   restore allowed ⇒ RESTORE_RISK.
7. **Status** → any violation/risk ⇒ INCOMPLETE; else COMPLETE (only if account evidence exists).
8. **Plan** → emit steps per rules above, canonical sort, renumber, serialize deterministically.
9. **Confidence** → flags (no account observation, ambiguous identity, conflicting same-time
   evidence, media extraction low-confidence, intent unclear) route to `repair.md` LLM which answers
   a narrow factual question; the engine re-plans with the answer.

## Milestones & gates

| # | Deliverable | Gate |
|---|---|---|
| M0 | Log entry, skeleton package, config, loaders | `python3 code/main.py --help` runs |
| M1 | All parsers → Observation table; `--inspect <email>` prints a subject's timeline | every file parsed, 0 parse errors, counts per evidence_id |
| M2 | Eval harness (`code/evaluation/main.py`) on 32 samples | prints status acc, step P/R/F1, field acc, evidence acc, exact-sequence acc, per-case diff |
| M3 | identity + resolver + policy + planner (no LLM) | ≥ 90% exact-sequence on samples |
| M4 | Rule iteration driven by diffs | ≈100% on samples without case-specific code |
| M5 | `llm.py` + intent LLM + media VLM extraction (cached) + usage ledger | identical output with warm cache; usage.json populated |
| M6 | Full 518 run + `validate.py` | 518 rows sorted; valid JSON; consecutive step_no; no evidence after audit_at; every remediation has matching verification; NOT_APPLICABLE count ≈ 10 |
| M7 | Confidence routing + fact-only repair | flagged-case list reviewed; repair changes only flagged cases |
| M8 | ≥ 6 custom eval cases (fixture overlays): later-evidence trap, old-email-hash match, decoy look-alike, sync/restore recreation, tombstone with PII, legal-hold retain, multilingual non-deletion | all pass |
| M9 | (optional) per-case LLM-agent baseline on samples for model-comparison table | numbers in report |
| M10 | evaluation_report.md, usage_report.md, README, `code.zip`, final log | README packaging command succeeds; zip has no dataset/venv/archives |

## Scoring tactics
- Exact identifiers and canonical ordering are code — never LLM-authored.
- Prefer completeness of verification (every relevant resource) — samples show the grader expects it.
- Never cite evidence captured after audit_at; never use organizer files; no case_id logic anywhere.
- Deterministic: sorted iteration, `json.dumps(..., ensure_ascii=False, separators=(",",":"))`,
  temperature 0, cached LLM answers committed to `code/cache/` so reruns are bit-identical.
- Sanity distribution checks vs `reported_status` to catch systematic bugs.

## Verification
```bash
cd <repo root>
python3 code/main.py --no-llm                       # deterministic baseline, writes output.csv
python3 code/evaluation/main.py --split sample      # sample metrics + diffs
python3 code/evaluation/main.py --split custom      # custom trap cases
python3 code/main.py                                # full run with LLM/VLM (cache-backed)
python3 -m audit.validate output.csv                # contract checks (run from code/)
python3 code/evaluation/main.py --write-reports     # regenerate evaluation/usage reports
zip -r code.zip README.md code -x "*/__pycache__/*" "*/.venv/*" "*/venv/*" "*/node_modules/*" "*/.git/*" "*/.DS_Store"
```
Done = sample exact-sequence ≈100%, custom cases pass, validator clean on 518 rows, both reports
generated, log.txt has an entry for every turn.

## Decision update — offline build (user choice)

The user chose **no hosted API**. Screenshots are read with a local OCR model (RapidOCR, ONNX on CPU)
plus a layout-aware interpreter (`audit/evidence/media.py`); intent is multilingual rules
(`audit/intent.py`). LLM repair pass dropped: remaining sample misses are evidence-ceiling cases, not
reasoning errors. Final: samples status 1.000 / step F1 0.984 / evidence 1.000 / sequence 0.875;
custom cases 8/8; 518-row output passes the validator; 0 API calls, $0.
