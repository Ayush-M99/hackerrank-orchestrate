# Usage Report — final full-dataset run

Run that produced the submitted `output.csv` (all 518 requests):

```bash
python3 code/main.py            # engine + LLM agent layer (NVIDIA build)
```

Counters come from `code/cache/usage.json` (written by `main.py`) and the token ledger in
`agent/llm.py`. The figures below are from the first, uncached run, when every model call went to
the API. Every answer is cached in `code/cache/llm/`, so a rerun makes 0 API calls (667 cache hits) and reproduces the same CSV.

## Models

| Provider | Model | Role |
|---|---|---|
| NVIDIA build (integrate.api.nvidia.com) | `nvidia/nemotron-3-ultra-550b-a55b` | Investigator agent (tool-use loop on routed cases) + intent dispute judge |
| NVIDIA build (integrate.api.nvidia.com) | `nvidia/nemotron-3.5-lightning-30b-a3b` | Intent labels for every unique request text (batched 15/call, thinking off) |
| NVIDIA build (integrate.api.nvidia.com) | `openai/gpt-oss-20b` | Fallback for both roles when the primary model is unavailable |
| Local (RapidOCR 1.2.3, ONNX) | DBNet + CRNN | Reads the 11 screenshots used by the engine |
| Local (Poppler pdftotext / pypdf) | — | Reads the 4 PDFs |

## Per-model calls and tokens (final full run)

| Model | API calls | Failed calls (HTTP 429 after 4 retries) | Input tokens | Output tokens | Total tokens | Model time (s) |
|---|---|---|---|---|---|---|
| `nvidia/nemotron-3-ultra-550b-a55b` | 632 | 3 | 1,510,294 | 37,819 | 1,548,113 | 2920.2 |
| `nvidia/nemotron-3.5-lightning-30b-a3b` | 25 | 0 | 23,062 | 10,869 | 33,931 | 109.1 |
| **Overall** | **657** | **3** | **1,533,356** | **48,688** | **1,582,044** | |

## Per-request figures

| Figure | Value |
|---|---|
| Requests | 518 |
| Model calls per request (average) | 1.27 |
| Tokens total / per request (average) | 1,582,044 / 3,054 |
| Input / output tokens per request | 2,960 / 94 |
| Cases routed to the investigator | 118 (23%) |
| Tokens per routed case (investigator only, approx.) | 13,120 |
| Estimated cost total / per request | **$0.00 / $0.00**: NVIDIA build free hosted endpoints (no per-token billing on this account) |
| Wall-clock of the cold run | 620 s (6 parallel investigations) |
| Wall-clock of a cached rerun | 2.6 s |

If these calls were billed, cost would be total tokens × the provider's per-token price; the
token counts above are the inputs for that estimate.

The 3 failed calls ended 3 investigations early (the rules answer stood for those cases). They
were completed by the next run, which made 10 further Ultra calls (≈30k tokens). A third run made
0 calls, and every run produced a byte-identical `output.csv`.

Separate from the submission run: `evaluation/vision_crosscheck.py` made 11 calls to
`nvidia/nemotron-3.5-super-vl-120b-a12b` (23,632 input / 1,663 output tokens), and
`evaluation/agent_eval.py` made 15 intent-comparison calls (5 models × 3 batches) plus
12 investigator calls on the samples. All are cached as well.

## What the agent did on this run

- Intent: 375 unique texts labelled by the LLM, 4 rule/LLM disputes sent to the judge, 0 cases where the vote changed the rule verdict.
- Investigations: 118 routed cases; verdicts {'confirm': 6, 'revise': 112}; tool calls {'workflow_candidates': 118, 'subject_evidence': 118, 'resource_timeline': 287, 'submit_decision': 118}.
- Account revisions accepted by the evidence gate: 0. The rest are kept as reviewer concerns in `code/cache/agent_run.json`.

## Efficiency notes

- Only uncertain cases reach the expensive model; intent is batched 15 texts per call, with
  thinking disabled on the Nemotron hybrids (≈0.3 s instead of ≈30 s per call; with the tuned
  prompt it labels 42/42 labelled texts correctly).
- Evidence is parsed once and indexed by identifier, so engine cost per request stays at ~1 ms.
- Retries with backoff absorb most 429/502/503 responses from the free tier. The fallback model takes
  over when the primary fails on a conversation's first turn.
- Fault tolerance: Retry-After is honoured; a circuit breaker goes cache-only on 401/403 or a dead
  network; `--agent-budget` caps total model time; any agent failure falls back to the engine's
  answer (all tested in `failure_injection.py`).
- No API key is stored anywhere: it is read from `NVIDIA_API_KEY` or injected by the egress proxy.
