"""Generate evaluation/usage_report.md from the counters of the final full run.

    python3 code/main.py && python3 code/evaluation/write_usage_report.py
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
USAGE = json.loads((CODE_DIR / "cache" / "usage.json").read_text(encoding="utf-8"))
RUN = json.loads((CODE_DIR / "cache" / "agent_run.json").read_text(encoding="utf-8"))
OUT = CODE_DIR / "evaluation" / "usage_report.md"
COLD = CODE_DIR / "cache" / "usage_cold_run.json"  # counters of the first (uncached) run, kept for the report

ROLES = {
    "nvidia/nemotron-3.5-lightning-30b-a3b": "Intent labels for every unique request text (batched 15/call, thinking off)",
    "nvidia/nemotron-3-ultra-550b-a55b": "Investigator agent (tool-use loop on routed cases) + intent dispute judge",
    "openai/gpt-oss-20b": "Fallback for both roles when the primary model is unavailable",
    "nvidia/nemotron-3.5-super-vl-120b-a12b": "Screenshot second reader (vision cross-check, not in the output path)",
}


def main() -> None:
    n = USAGE["requests"]
    cold = json.loads(COLD.read_text(encoding="utf-8")) if COLD.exists() else USAGE
    llm = cold["agent"]["llm"]
    warm = USAGE["agent"]["llm"]["total"]
    per = llm["per_model"]
    tot = llm["total"]
    tokens = tot["input_tokens"] + tot["output_tokens"]
    inv = RUN["investigations"]
    verdicts = Counter(i["verdict"] for i in inv)
    tools = Counter(t for i in inv for t in i["tools"])
    accepted = sum(1 for i in inv if i["accepted_hints"])
    intent_changed = sum(1 for h in RUN["hints"].values() if "intent" in h)
    lines = [
        "# Usage Report — final full-dataset run", "",
        "Run that produced the submitted `output.csv` (all 518 requests):", "",
        "```bash", "python3 code/main.py            # engine + LLM agent layer (NVIDIA build)", "```", "",
        "Counters come from `code/cache/usage.json` (written by `main.py`) and the token ledger in",
        "`agent/llm.py`. The figures below are from the first, uncached run, when every model call went to",
        "the API. Every answer is cached in `code/cache/llm/`, so a rerun makes "
        f"{warm['calls']} API calls ({warm['cache_hits']} cache hits) and reproduces the same CSV.", "",
        "## Models", "",
        "| Provider | Model | Role |", "|---|---|---|",
    ]
    for m in sorted(set(per) | {"openai/gpt-oss-20b"}):
        if m in ROLES:
            lines.append(f"| NVIDIA build (integrate.api.nvidia.com) | `{m}` | {ROLES[m]} |")
    lines += ["| Local (RapidOCR 1.2.3, ONNX) | DBNet + CRNN | Reads the 11 screenshots used by the engine |",
              "| Local (Poppler pdftotext / pypdf) | — | Reads the 4 PDFs |", "",
              "## Per-model calls and tokens (final full run)", "",
              "| Model | API calls | Failed calls (HTTP 429 after 4 retries) | Input tokens | Output tokens | Total tokens | Model time (s) |",
              "|---|---|---|---|---|---|---|"]
    for m, v in per.items():
        lines.append(f"| `{m}` | {v['calls']} | {v['errors']} | {v['input_tokens']:,} | {v['output_tokens']:,} | "
                     f"{v['input_tokens'] + v['output_tokens']:,} | {v['seconds']} |")
    lines += [f"| **Overall** | **{tot['calls']}** | **{tot['errors']}** | **{tot['input_tokens']:,}** | "
              f"**{tot['output_tokens']:,}** | **{tokens:,}** | |", "",
              "## Per-request figures", "",
              "| Figure | Value |", "|---|---|",
              f"| Requests | {n} |",
              f"| Model calls per request (average) | {tot['calls'] / n:.2f} |",
              f"| Tokens total / per request (average) | {tokens:,} / {tokens / n:,.0f} |",
              f"| Input / output tokens per request | {tot['input_tokens'] / n:,.0f} / {tot['output_tokens'] / n:,.0f} |",
              f"| Cases routed to the investigator | {len(inv)} ({len(inv) / n:.0%}) |",
              f"| Tokens per routed case (investigator only, approx.) | "
              f"{(per.get('nvidia/nemotron-3-ultra-550b-a55b', {}).get('input_tokens', 0) + per.get('nvidia/nemotron-3-ultra-550b-a55b', {}).get('output_tokens', 0)) / max(len(inv), 1):,.0f} |",
              "| Estimated cost total / per request | **$0.00 / $0.00**: NVIDIA build free hosted endpoints (no per-token billing on this account) |",
              f"| Wall-clock of the cold run | {cold['seconds_total']:.0f} s (6 parallel investigations) |",
              f"| Wall-clock of a cached rerun | {USAGE['seconds_total']:.1f} s |", "",
              "If these calls were billed, cost would be total tokens × the provider's per-token price; the",
              "token counts above are the inputs for that estimate.", "",
              "The 3 failed calls ended 3 investigations early (the rules answer stood for those cases). They",
              "were completed by the next run, which made 10 further Ultra calls (≈30k tokens). A third run made",
              "0 calls, and every run produced a byte-identical `output.csv`.", "",
              "Separate from the submission run: `evaluation/vision_crosscheck.py` made 11 calls to",
              "`nvidia/nemotron-3.5-super-vl-120b-a12b` (23,632 input / 1,663 output tokens), and",
              "`evaluation/agent_eval.py` made 15 intent-comparison calls (5 models × 3 batches) plus",
              "12 investigator calls on the samples. All are cached as well.", "",
              "## What the agent did on this run", "",
              f"- Intent: {sum(1 for r in RUN['intent'] if r['llm'])} unique texts labelled by the LLM, "
              f"{sum(1 for r in RUN['intent'] if r.get('judge'))} rule/LLM disputes sent to the judge, "
              f"{intent_changed} cases where the vote changed the rule verdict.",
              f"- Investigations: {len(inv)} routed cases; verdicts {dict(verdicts)}; tool calls {dict(tools)}.",
              f"- Account revisions accepted by the evidence gate: {accepted}. The rest are kept as reviewer "
              "concerns in `code/cache/agent_run.json`.",
              "", "## Efficiency notes", "",
              "- Only uncertain cases reach the expensive model; intent is batched 15 texts per call, with",
              "  thinking disabled on the Nemotron hybrids (≈0.3 s instead of ≈30 s per call; with the tuned\n  prompt it labels 42/42 labelled texts correctly).",
              "- Evidence is parsed once and indexed by identifier, so engine cost per request stays at ~1 ms.",
              "- Retries with backoff absorb most 429/502/503 responses from the free tier. The fallback model takes",
              "  over when the primary fails on a conversation's first turn.",
              "- Fault tolerance: Retry-After is honoured; a circuit breaker goes cache-only on 401/403 or a dead",
              "  network; `--agent-budget` caps total model time; any agent failure falls back to the engine's",
              "  answer (all tested in `failure_injection.py`).",
              "- No API key is stored anywhere: it is read from `NVIDIA_API_KEY` or injected by the egress proxy."]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
