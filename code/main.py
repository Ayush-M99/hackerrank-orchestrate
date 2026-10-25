"""Ghost Data Still Exists — deletion-audit agent.

Rules engine + LLM agent layer (NVIDIA build hosted models). The agent labels request intent and
investigates uncertain cases through read-only engine tools; the engine builds every step.
LLM answers are cached in code/cache/llm, so a rerun without network reproduces the same output.

Usage (from the repository root):
    python3 code/main.py                       # agent run: dataset/deletion_requests.csv -> output.csv
    python3 code/main.py --no-llm              # rules engine only (no model calls)
    python3 code/main.py --requests sample_deletion_requests.csv --out /tmp/sample_pred.csv
    python3 code/main.py --inspect someone@example.com --at 2026-09-15T12:00:00Z
    python3 code/main.py --fresh-ocr           # ignore cached OCR and re-read every screenshot
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from audit.config import CACHE_DIR, DATASET_DIR, OUTPUT_PATH, case_sort_key  # noqa: E402
from audit.engine import AuditEngine  # noqa: E402
from audit.evidence.media import OCR_CACHE, OCR_STATS  # noqa: E402
from audit.evidence.text_docs import PDF_STATS  # noqa: E402
from audit.loaders import load_requests  # noqa: E402

USAGE_PATH = CACHE_DIR / "usage.json"


AGENT_RUN_PATH = CACHE_DIR / "agent_run.json"


def run(requests_file: str, out_path: Path, dataset_dir: Path, verbose: bool = False,
        use_llm: bool = False, workers: int = 4, budget_s: float | None = 3600.0) -> list:
    start = time.perf_counter()
    requests = sorted(load_requests(requests_file, dataset_dir), key=lambda r: case_sort_key(r["case_id"]))
    engine = AuditEngine(dataset_dir, verbose=verbose, requests=requests)
    agent_info = {}
    results = None
    if use_llm:
        try:
            from agent.llm import LEDGER, NvidiaClient, api_reachable
            from agent.orchestrator import dump, run_agent
            online = api_reachable()
            if not online:
                print("[agent] NVIDIA API not reachable: using cached model answers only", file=sys.stderr)
            client = NvidiaClient(offline=not online, budget_s=budget_s)
            results, review = run_agent(engine, requests, client, workers=workers,
                                        log=lambda m: print(m, file=sys.stderr))
            if client.trip_reason:
                print(f"[agent] switched to cache-only mode: {client.trip_reason}", file=sys.stderr)
            agent_info = {"llm": LEDGER.as_dict(), "online": online, "cache_only_reason": client.trip_reason,
                          "routed_cases": len(review["investigations"]), "hinted_cases": len(review["hints"])}
            if requests_file == "deletion_requests.csv":
                dump(AGENT_RUN_PATH, review)
        except Exception as exc:  # any agent-layer failure: the engine's own answers are still complete
            print(f"[agent] disabled after error {exc!r}; writing rules-engine answers", file=sys.stderr)
            agent_info, results = {"error": repr(exc)}, None
    if results is None:
        results = [engine.audit(r) for r in requests]
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["case_id", "deletion_status", "steps_json"])
        for res in results:
            w.writerow([res.case_id, res.status, res.steps_json()])
    elapsed = time.perf_counter() - start
    flags: dict[str, int] = {}
    for r in results:
        for f in r.flags:
            flags[f] = flags.get(f, 0) + 1
    usage = {
        "requests_file": requests_file, "requests": len(results), "seconds_total": round(elapsed, 2),
        "mode": "agent" if use_llm else "rules-only",
        "llm_api_calls": agent_info.get("llm", {}).get("total", {}).get("calls", 0),
        "llm_input_tokens": agent_info.get("llm", {}).get("total", {}).get("input_tokens", 0),
        "llm_output_tokens": agent_info.get("llm", {}).get("total", {}).get("output_tokens", 0),
        "estimated_cost_usd": 0.0,  # NVIDIA build free endpoints; list-price equivalents in usage_report.md
        "agent": agent_info,
        "ocr": {k: round(v, 2) if isinstance(v, float) else v for k, v in OCR_STATS.items()},
        "pdf": dict(PDF_STATS),
        "observations": len(engine.observations), "flags": flags,
        "status_counts": {s: sum(r.status == s for r in results) for s in ("COMPLETE", "INCOMPLETE", "NOT_APPLICABLE")},
    }
    unreadable = OCR_STATS["unreadable"] + PDF_STATS["unreadable"]
    if unreadable:
        print(f"WARNING: {len(unreadable)} evidence file(s) could not be read: {unreadable}. "
              "Install code/requirements.txt (or keep code/cache/) for full results.", file=sys.stderr)
    if requests_file == "deletion_requests.csv":
        USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        USAGE_PATH.write_text(json.dumps(usage, indent=2), encoding="utf-8")
    print(f"wrote {len(results)} rows -> {out_path} in {elapsed:.1f}s "
          f"({sum(flags.values())} flags, OCR runs {OCR_STATS['ocr_model_runs']}, cache hits {OCR_STATS['cache_hits']})",
          file=sys.stderr)
    return results


def inspect(email: str, at: str, dataset_dir: Path) -> None:
    engine = AuditEngine(dataset_dir)
    subjects = engine.identities.resolve(email)
    print("subjects:", [(s.user_id, s.name, sorted(s.ids.emails)) for s in subjects])
    for s in subjects:
        for rid in sorted(engine.relevant_resources(s, at)):
            print(f"\n## {rid}")
            for o in engine.by_resource.get(rid, []):
                mark = " " if o.available_at <= at else "x"
                print(f" {mark} {o.observed_at} avail={o.available_at} {o.evidence_id:12} {o.source_kind:14} "
                      f"cat={o.category or '-':20} res={o.result or '-':12} exists={o.exists} pii={o.has_pii} "
                      f"en={o.enabled} restore={o.restore_allowed}")
            for a in engine.activities.history(rid, "9999"):
                print(f"   {a.event_time} {a.activity_id:14} {a.event_type:18} {a.reported_result:8} {a.details[:90]}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--requests", default="deletion_requests.csv", help="request CSV inside the dataset dir")
    p.add_argument("--out", default=str(OUTPUT_PATH))
    p.add_argument("--dataset", default=str(DATASET_DIR))
    p.add_argument("--inspect", metavar="EMAIL")
    p.add_argument("--at", default="9999-12-31T23:59:59Z", help="audit time for --inspect")
    p.add_argument("--fresh-ocr", action="store_true", help="delete cached OCR before running")
    p.add_argument("--no-llm", action="store_true", help="rules engine only, no model calls")
    p.add_argument("--workers", type=int, default=4, help="parallel agent investigations")
    p.add_argument("--agent-budget", type=float, default=3600.0,
                   help="max seconds of model calls per run; then cache-only, rules answers for the rest")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    if args.fresh_ocr and OCR_CACHE.exists():
        shutil.rmtree(OCR_CACHE)
    if args.inspect:
        inspect(args.inspect, args.at, Path(args.dataset))
        return
    run(args.requests, Path(args.out), Path(args.dataset), args.verbose, use_llm=not args.no_llm,
        workers=args.workers, budget_s=args.agent_budget)


if __name__ == "__main__":
    main()
