# Ghost Data Still Exists — deletion-audit agent

Audits every request in `dataset/deletion_requests.csv` and writes `output.csv`
(`case_id,deletion_status,steps_json`) to the repository root.

Two layers:
- an **evidence engine** (deterministic code + local OCR) that parses all 94 evidence files,
  reconstructs each subject's state at `audit_at` and builds the ordered steps; and
- an **LLM agent layer** on NVIDIA build hosted models that labels request intent (majority vote
  of rules + two models) and **investigates every case the engine flagged as uncertain** by calling
  read-only engine tools (`workflow_candidates`, `subject_evidence`, `resource_timeline`) and
  submitting a verdict. Its facts reach the output only through a verification gate.

Every model answer is cached in `code/cache/llm/`, so rerunning without network or an API key
reproduces `output.csv` exactly (`--no-llm` runs the engine alone).

## Setup and run

```bash
# from the repository root (Python 3.10+; tested on 3.13)
pip install -r code/requirements.txt        # optional: local OCR + pypdf. Without them the caches in code/cache/{ocr,pdf} are used
export NVIDIA_API_KEY=nvapi-...              # optional: only needed for model calls not already cached
python3 code/main.py                        # agent run -> output.csv (cache-backed: ~2 s; cold: ~15 min)
python3 code/main.py --no-llm               # engine only, no model calls
python3 code/evaluation/main.py             # metrics + diffs on the 32 labelled samples (--agent for the agent layer)
python3 code/evaluation/agent_eval.py       # rules vs agent vs ungated ablation + intent model comparison
python3 code/evaluation/vision_crosscheck.py  # OCR vs hosted vision model on all screenshots
python3 code/evaluation/custom_cases.py     # 10 custom trap cases
python3 code/evaluation/adversarial_checks.py  # 23 targeted checks (external review findings + organizer rulings)
python3 code/evaluation/robustness.py       # perturbation probes (determinism, row order, email noise, cutoff, OCR ablation, intent, unseen file, 10x scale)
cd code && python3 -m audit.validate ../output.csv   # output contract checks
```

Debug a person's evidence timeline: `python3 code/main.py --inspect email@example.com --at 2026-09-15T12:00:00Z`.

## Architecture

```
                         ┌──────────── agent layer (code/agent, NVIDIA build) ────────────┐
request text ──► rules intent ─┬─► Nemotron-3.5-Lightning ─┬─► majority vote ─► intent hint
                               └── (dispute) Nemotron-3-Ultra judge ┘
engine answer ──► flagged? ──► Nemotron-3-Ultra tool loop (fallback gpt-oss-20b)
                                 tools: workflow_candidates · subject_evidence · resource_timeline
                                 └─► submit_decision ─► gate (cited evidence must name account+person)
                                                          └─► account hint
                         └────────────────────────────────────────────────────────────────┘
hints ──► engine re-audit ──► steps (always built by code) ──► validator ──► output.csv

evidence files (94) ──► parsers ──► Observation table ──┐
  JSON exports/bundles/ledgers, SQLite snapshots,       │
  6 log syntaxes (trace-id stitching), handover text,   ├─► per request:
  PDFs (pdftotext), screenshots (local OCR + layout)    │     intent → identity → resources → state@audit_at
system_activity.csv ──► catalog links, workflow runs ───┘     → policy (deletion_rules.csv) → canonical steps
```

| Module | Responsibility |
|---|---|
| `audit/evidence/records.py` | One normalizer for every structured record: category, exists, PII present, enabled / restore flags, identifiers (regex over all string values) |
| `audit/evidence/{json_records,sql,logs,text_docs,media}.py` | Format parsers; logs join lookup keys to results by trace id; screenshots are regrouped into header / table rows / detail panel |
| `audit/identity.py` | Current + historical emails, phones, hashes (incl. sha256 of every email ever held) |
| `audit/activity.py` | Catalog aliases, **workflow-run matching** of requests to accounts, **label-free sub-minute phase attribution** of actions whose records carry no identifiers |
| `audit/intent.py` | Multilingual deletion / non-deletion rules |
| `audit/policy.py` | Category inference from content, required treatment, compliance check |
| `audit/engine.py` | Episode scoping, state at `audit_at`, absence evidence, step generation and canonical ordering |
| `audit/validate.py` | Submission contract checks |
| `agent/llm.py` | NVIDIA OpenAI-compatible client: retries, model fallback, disk cache, token ledger |
| `agent/intent_llm.py`, `agent/orchestrator.py` | Batched LLM intent labels, dispute judge, routing, hint merge |
| `agent/tools.py`, `agent/investigator.py` | Read-only engine tools, tool-use loop, evidence gate |
| `agent/vision.py` | Hosted VLM second reader for screenshots (agreement report) |
| `prompts/*.md` | Intent, investigator and vision prompts |

Key rules (all derived from the spec and the labelled samples, never from case ids):
- Only evidence with `captured_at ≤ audit_at` decides state or is cited; workflow statuses and activity results are claims.
- Exact normalized identifier matching only; a record that names someone else is never linked through a matching lookup key (decoys).
- Steps: findings → remediation → verification; within a phase the spec's operation order, then `system_id`, `resource_id`. Remediation disables flows and blocks restores before touching records. Verification covers every relevant resource's required end state.

See `evaluation/evaluation_report.md` for metrics and `evaluation/usage_report.md` for model usage and cost.
