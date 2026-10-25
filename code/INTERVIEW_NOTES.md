# Interview notes — Ghost Data Still Exists

## 1. Architecture in one breath
An evidence engine turns 94 heterogeneous files into one `Observation` table. It reconstructs each
requester's state at `audit_at` and applies `deletion_rules.csv`. It then builds the ordered steps
deterministically.

An LLM agent layer on NVIDIA build hosted models sits on top:
- **Intent:** rules + Nemotron-3.5-Lightning label every request text. Disputes go to a Nemotron-3-Ultra
  judge, and the majority wins.
- **Investigation:** every case the engine flagged as uncertain goes to a Nemotron-3-Ultra tool-use
  loop. It calls read-only engine tools and submits a verdict.
- **Gate:** the agent's facts become engine hints only if they pass the gate.
- **Steps:** they are always written by code, so identifiers and ordering are exact.
- **Cache:** every model answer is cached, so reruns are offline and bit-identical.

## 2. Investigation approach (what is hard in the data)
- **Identity:** the request email may be historical. We take current and historical emails, phones and
  hashes, plus the sha256 of every email ever held. Matching is exact only, never fuzzy, so look-alike
  decoys (`g.silva76.jr@` vs `g.silva76@`) are never linked. A record that names someone else is never
  linked through a matching lookup key.
- **Which account?** The link from request to account exists only in workflow activity. We match the
  "submitted primary profile" DELETE_RECORD run in `[reported_at − 90 min, +15 min]`, using:
  - status agreement (COMPLETE↔SUCCESS, PARTIALLY_COMPLETE↔PARTIAL, NOT_STARTED↔FAILED);
  - evidence ownership;
  - one-to-one propagation;
  - a label-free **sub-minute phase fingerprint**: a run issues its later actions at a fixed phase mod
    60 s. The phase is learned as the histogram mode over all feasible pairs.
  Pure 3-way ties are not asserted.
- **Time:** we cite only evidence with manifest `captured_at ≤ audit_at`. Ordering uses each record's
  own `observed_at`. Repeat requesters get episode scoping.
- **Absence proof:** we use SQL snapshot scope (a full capture of a system that lacks the record) and
  account tombstones.
- **Formats:** six log syntaxes are stitched by trace_id. We also read SQLite replicas (drift), PDFs
  (pdftotext/pypdf) and screenshots (RapidOCR + a layout interpreter for header, rows and panel). A
  hosted VLM cross-check is in `evaluation/vision_crosscheck.md`.

## 3. Remediation planning
- **Order:** FINDING, then REMEDIATION, then VERIFICATION. Within a phase, we follow the spec's
  operation order, then system_id, then resource_id. This means data flows are disabled and restores
  blocked before records are deleted, redacted or anonymised.
- **Policy:**
  - Category comes from content, not from the system: an opt-in contact copy means DELETE, and an
    attachment means DELETE, not REDACT.
  - Tombstones: REDACT, keeping the user reference. Analytics: ANONYMIZE. Audit and legal records:
    RETAIN, and they must still be present.
  - A record whose retention has expired loses its RETAIN rule.
- **Verification** covers the final state of every relevant resource, as the samples require.
  COMPLETE cites the proving evidence. INCOMPLETE uses empty evidence for future work.

## 4. Why the agent cannot silently break the CSV (key design decision)
In `evaluation/agent_eval.py` we measured three variants:
- rules alone;
- the gated agent;
- an ungated ablation that applies whatever account the agent proposes.

The investigator is cautious. It often says "no evidence proves which account". Accepting that blindly
cost about 6.6 points of exact-sequence accuracy on the 30 scored samples. The gate therefore accepts an
account revision only when the agent cites an evidence or activity id it was shown, and that item names
both the account and the requester. Its other findings are recorded as review concerns
(`cache/agent_run.json`) for a human. The intent vote did change answers on the samples: four LLM
"not a deletion, just a verification" labels were outvoted by the rules and the Ultra judge.

## 4b. Failure handling
Model failures can only cost the agent layer, never the answer:
- **Free-tier errors:** 429 and 5xx get retries with backoff, honouring Retry-After, then the next model
  in the chain, even in the middle of a conversation.
- **Bad key or no network:** a 401/403 or a dead network trips a circuit breaker to cache-only.
- **Time:** a run-time budget caps total model time.
- **Crashes:** any exception in the agent layer means the engine's answer is written.
- **Prompt injection:** a clear rule verdict needs two models to agree before it is overturned.
- **Tests:** `failure_injection.py` reproduces each case. A no-network, stdlib-only, clean-room run of
  the zip reproduces `output.csv` byte-for-byte.

## 5. Evaluation
- Metrics: status accuracy, step P/R/F1, evidence accuracy, field accuracy and exact sequence, on 32
  samples and on the 30 the organizers allow (18 and 20 are excluded).
- Suites:
  - 10 custom trap datasets;
  - 23 adversarial checks (from an external review plus the organizer rulings);
  - robustness probes: determinism, row order, email noise, earlier cutoff, OCR ablation, intent
    paraphrases, unseen file, 10x scale;
  - the contract validator;
  - intent model comparison (Lightning, Ultra, gpt-oss-20b, GLM-5.3, MiniMax-M3.1-flash).

## 6. Conscious trade-offs to mention
- `case_04`: no trace of the subject survives, yet gold says COMPLETE. We keep COMPLETE and flag it
  instead of failing closed.
- `case_07` vs organizer ruling 3 (repeat-request carry-over): sample gold contradicts the ruling, so
  the gold-consistent behaviour is kept and the conflict is documented.
- `case_23`: three equally plausible runs; the gold account is one of them. We assert nothing rather
  than guess. The agent independently reached the same conclusion.
